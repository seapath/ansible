# Copyright (C) 2026, RTE (http://www.rte-france.com)
# SPDX-License-Identifier: Apache-2.0

"""Tests for roles/seapath_alloc/files/seapath-container-napi."""

import struct

import pytest

from support import add_seapath_alloc_to_path, load_script

add_seapath_alloc_to_path()

napi = load_script(
    "roles/seapath_alloc/files/seapath-container-napi",
    "seapath_container_napi",
)


def test_veth_fixed_reads_the_marker(tmp_path):
    version = tmp_path / "version"
    version.write_text("veth-napi-rt-v2 6.12.121-1\n")
    assert napi.veth_fixed(str(version)) == "veth-napi-rt-v2 6.12.121-1"


def test_veth_fixed_refuses_another_version_or_none(tmp_path):
    version = tmp_path / "version"
    version.write_text("1.0\n")
    assert napi.veth_fixed(str(version)) is None
    # The stock module has no version file at all.
    assert napi.veth_fixed(str(tmp_path / "missing")) is None


def test_nic_irq_cpus_reads_both_forms(tmp_path):
    conf = tmp_path / "nic-irq-affinity.conf"
    conf.write_text(
        "# Ansible managed\n"
        "eno12419 slot=irq12419:4\n"
        "eno1 8-9  # a comment\n"
        "broken\n"
        "eno2 notacpu\n"
    )
    assert napi.nic_irq_cpus(str(conf)) == [4, 8, 9]
    assert napi.nic_irq_cpus(str(tmp_path / "missing")) == []


def _dev(net, name, ifindex, iflink, flags=0x1003):
    d = net / name
    d.mkdir()
    (d / "ifindex").write_text(f"{ifindex}\n")
    (d / "iflink").write_text(f"{iflink}\n")
    (d / "flags").write_text(f"{flags:#x}\n")


def test_veth_up_finds_the_peer_in_the_namespace(tmp_path):
    # The P7's pair: mac0 and pbf name each other; pb0, the platform's
    # macvlan, has its link on the host.
    _dev(tmp_path, "lo", 1, 1)
    _dev(tmp_path, "pb0", 2, 9)
    _dev(tmp_path, "pbf", 4, 5)
    _dev(tmp_path, "mac0", 5, 4)
    assert napi.veth_up(str(tmp_path), "mac0") == ("pbf", 5)


def test_veth_up_waits_for_the_pair(tmp_path):
    # Before the start renames it, mac0 is the platform's macvlan.
    _dev(tmp_path, "mac0", 2, 9)
    assert napi.veth_up(str(tmp_path), "mac0") == ("", 0)
    assert napi.veth_up(str(tmp_path), "absent") == ("", 0)


def test_veth_up_waits_for_the_interface_up(tmp_path):
    _dev(tmp_path, "pbf", 4, 5)
    _dev(tmp_path, "mac0", 5, 4, flags=0x1002)
    assert napi.veth_up(str(tmp_path), "mac0") == ("", 0)


def test_nl_attrs_reads_what_nl_attr_writes():
    buf = napi.nl_attr(1, struct.pack("I", 7)) + napi.nl_attr(2, b"netdev\0")
    assert len(buf) % 4 == 0
    attrs = napi.nl_attrs(buf)
    assert struct.unpack("I", attrs[1])[0] == 7
    assert attrs[2] == b"netdev\0"


class FakeNetlink:
    def __init__(self, answers):
        self.answers = list(answers)
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)

    def recv(self, _size):
        return self.answers.pop(0)


def _nlmsg(typ, body):
    return struct.pack("IHHII", 16 + len(body), typ, 0, 1, 0) + body


def _napi(ifindex, pid):
    return (struct.pack("BBH", 11, 1, 0)
            + napi.nl_attr(napi.NETDEV_A_NAPI_IFINDEX, struct.pack("I", ifindex))
            + napi.nl_attr(napi.NETDEV_A_NAPI_PID, struct.pack("I", pid)))


def test_genl_request_reads_a_dump_until_done():
    sock = FakeNetlink([
        _nlmsg(30, _napi(5, 4439)) + _nlmsg(30, _napi(2, 2628)),
        _nlmsg(napi.NLMSG_DONE, struct.pack("i", 0)),
    ])
    out = napi.genl_request(sock, 30, napi.NLM_F_REQUEST | napi.NLM_F_DUMP,
                            napi.NETDEV_CMD_NAPI_GET)
    pids = [struct.unpack("I", napi.nl_attrs(m)[napi.NETDEV_A_NAPI_PID])[0]
            for m in out]
    assert pids == [4439, 2628]
    length, family, flags = struct.unpack_from("IHH", sock.sent[0])
    assert (length, family, flags) == (20, 30, 0x301)


def test_genl_request_raises_the_kernel_error():
    sock = FakeNetlink([_nlmsg(napi.NLMSG_ERROR, struct.pack("i", -95))])
    with pytest.raises(OSError) as exc:
        napi.genl_request(sock, 30, napi.NLM_F_REQUEST, napi.NETDEV_CMD_NAPI_GET)
    assert exc.value.errno == 95


@pytest.fixture
def harness(monkeypatch, capsys):
    record = {"entered": [], "threaded": [], "scheduled": [], "left": [], "groups": []}
    monkeypatch.setattr(napi, "setup_logging", lambda: None)
    monkeypatch.setattr(napi, "veth_fixed", lambda: "veth-napi-rt-v2 6.12.121-1")
    monkeypatch.setattr(napi, "nic_irq_cpus", lambda: [4])
    monkeypatch.setattr(napi, "group_cpus",
                        lambda name, group: record["groups"].append((name, group)) or [10])
    monkeypatch.setattr(napi, "payload_pid", lambda service: 1234)

    def enter(pid):
        record["entered"].append(pid)
        return "/fake/class/net", "/fake", True

    def threaded(net, iface):
        record["threaded"].append(iface)
        if iface == "bad0":
            raise OSError("bad0 is not up with its veth peer in the container after 30 s")
        return "pbf", [4439]

    def schedule(pids, cpus):
        record["scheduled"].append((pids, cpus))
        return []

    monkeypatch.setattr(napi, "enter", enter)
    monkeypatch.setattr(napi, "threaded", threaded)
    monkeypatch.setattr(napi, "leave",
                        lambda mnt, ro: record["left"].append((mnt, ro)) or True)
    monkeypatch.setattr(napi, "schedule", schedule)

    def run(argv):
        monkeypatch.setattr(napi.sys, "argv", ["seapath-container-napi"] + argv)
        try:
            napi.main()
        except SystemExit as exc:
            record["exit"] = exc.code
        else:
            record["exit"] = 0
        record["out"], record["err"] = capsys.readouterr()
        return record

    return run


def test_main_makes_the_napi_threaded_and_schedules_it(harness):
    r = harness(["p71-p7.service", "mac0"])
    assert r["exit"] == 0
    assert r["entered"] == [1234] and r["left"] == [("/fake", True)]
    assert r["threaded"] == ["mac0"]
    assert r["scheduled"] == [([4439], [4])]
    assert "p71-p7.service: mac0 (peer pbf) threaded" in r["out"]
    assert "FIFO 51 on core(s) 4" in r["out"]


def test_main_puts_the_threads_of_a_group_interface_on_its_cores(harness):
    r = harness(["p71-p7.service", "pbf@be"])
    assert r["exit"] == 0
    assert r["groups"] == [("p71-p7", "be")]
    assert r["threaded"] == ["pbf"]
    assert r["scheduled"] == [([4439], [10])]
    assert "p71-p7.service: pbf (peer pbf) threaded" in r["out"]
    assert "FIFO 51 on core(s) 10" in r["out"]


def test_main_places_each_interface_on_its_own_cores(harness):
    r = harness(["p71-p7", "mac0", "pbf@be"])
    assert r["threaded"] == ["mac0", "pbf"]
    assert r["scheduled"] == [([4439], [4]), ([4439], [10])]


def test_main_warns_without_the_cores_of_the_group(harness, monkeypatch):
    monkeypatch.setattr(napi, "group_cpus", lambda name, group: [])
    r = harness(["p71-p7", "pbf@be"])
    assert "no core of group be in /run/seapath-alloc/groups/p71-p7/groups" in r["err"]
    assert r["scheduled"] == [([4439], [])]
    assert "on core(s) their cores" in r["out"]


def test_main_goes_on_past_an_interface_it_cannot_set(harness):
    r = harness(["p71-p7", "bad0", "mac0"])
    assert r["exit"] == 0
    assert r["threaded"] == ["bad0", "mac0"]
    assert r["scheduled"] == [([4439], [4])]
    assert "warning: p71-p7.service: bad0 is not up" in r["err"]


def test_main_changes_nothing_without_the_fixed_veth(harness, monkeypatch):
    monkeypatch.setattr(napi, "veth_fixed", lambda: None)
    r = harness(["p71-p7", "mac0"])
    assert r["exit"] == 0
    assert r["entered"] == [] and r["threaded"] == [] and r["scheduled"] == []
    assert "mac0 left without NAPI" in r["out"]


def test_main_changes_nothing_without_a_container_process(harness, monkeypatch):
    monkeypatch.setattr(napi, "payload_pid", lambda service: 0)
    r = harness(["p71-p7", "mac0"])
    assert r["exit"] == 0
    assert r["entered"] == []
    assert "no process in its container" in r["err"]


def test_main_needs_an_interface(harness):
    r = harness(["p71-p7"])
    assert r["exit"] == 1
    assert "usage:" in r["err"]


def test_main_warns_without_nic_irq_cores(harness, monkeypatch):
    monkeypatch.setattr(napi, "nic_irq_cpus", lambda: [])
    r = harness(["p71-p7", "mac0"])
    assert "no NIC IRQ core" in r["err"]
    assert r["scheduled"] == [([4439], [])]
    assert "on core(s) their cores" in r["out"]


def test_main_says_when_it_cannot_enter(harness, monkeypatch):
    def enter(pid):
        raise OSError(1, "Operation not permitted")
    monkeypatch.setattr(napi, "enter", enter)
    r = harness(["p71-p7", "mac0"])
    assert r["exit"] == 0 and r["threaded"] == [] and r["left"] == []
    assert "namespaces of 1234" in r["err"]


def test_main_says_when_the_sysfs_stays_writable(harness, monkeypatch):
    monkeypatch.setattr(napi, "leave", lambda mnt, ro: False)
    r = harness(["p71-p7", "mac0"])
    assert "could not be made read-only again" in r["err"]
    assert "mac0 (peer pbf) threaded" in r["out"]


def test_main_says_which_threads_refused(harness, monkeypatch):
    monkeypatch.setattr(napi, "schedule", lambda pids, cpus: pids)
    r = harness(["p71-p7", "mac0"])
    assert "NAPI thread(s) [4439] of mac0 refused FIFO 51" in r["err"]


@pytest.fixture
def housekeeping(monkeypatch):
    class FakeTopology:
        def housekeeping_cpus(self):
            return [0, 1, 2, 3]
    monkeypatch.setattr(napi, "Topology", FakeTopology)


def test_group_cpus_reads_the_group(tmp_path, housekeeping):
    (tmp_path / "p71-p7").mkdir()
    (tmp_path / "p71-p7" / "groups").write_text("rt 6\nbe 10-11\n")
    assert napi.group_cpus("p71-p7", "be", root=str(tmp_path), wait=0) == [10, 11]
    assert napi.group_cpus("p71-p7", "rt", root=str(tmp_path), wait=0) == [6]


def test_group_cpus_without_the_group(tmp_path):
    (tmp_path / "p71-p7").mkdir()
    (tmp_path / "p71-p7" / "groups").write_text("rt 6\nbe x-y\nbad\n")
    assert napi.group_cpus("p71-p7", "be", root=str(tmp_path), wait=0) == []
    assert napi.group_cpus("p71-p7", "io", root=str(tmp_path), wait=0) == []
    assert napi.group_cpus("p72-p7", "be", root=str(tmp_path), wait=0) == []


def test_group_cpus_leaves_the_housekeeping_cores(tmp_path, housekeeping):
    # What seapath-container-pin writes for a group that fell back.
    (tmp_path / "p71-p7").mkdir()
    (tmp_path / "p71-p7" / "groups").write_text("rt 6\nbe 0-3\n")
    assert napi.group_cpus("p71-p7", "be", root=str(tmp_path), wait=0) == []


def test_group_cpus_waits_for_the_file(tmp_path, housekeeping, monkeypatch):
    def sleep(_s):
        (tmp_path / "p71-p7").mkdir()
        (tmp_path / "p71-p7" / "groups").write_text("be 10\n")
    monkeypatch.setattr(napi.time, "sleep", sleep)
    assert napi.group_cpus("p71-p7", "be", root=str(tmp_path), wait=30) == [10]


def test_payload_pid_takes_a_process_of_the_payload(monkeypatch):
    monkeypatch.setattr(napi, "cgroup_root", lambda service: "/cg/p71-p7.service")
    monkeypatch.setattr(napi, "service_cgroups",
                        lambda root: (["/cg/empty", "/cg/libpod-payload-x"], ["/cg/runtime"]))
    monkeypatch.setattr(napi, "cgroup_procs",
                        lambda d: [4041, 4042] if d.endswith("payload-x") else [])
    assert napi.payload_pid("p71-p7.service") == 4041


def test_payload_pid_waits_for_a_process(monkeypatch):
    answers = iter([[], [4041]])
    monkeypatch.setattr(napi.time, "sleep", lambda s: None)
    monkeypatch.setattr(napi, "cgroup_root", lambda service: "/cg/p71-p7.service")
    monkeypatch.setattr(napi, "service_cgroups",
                        lambda root: (["/cg/libpod-payload-x"], []))
    monkeypatch.setattr(napi, "cgroup_procs", lambda d: next(answers))
    assert napi.payload_pid("p71-p7.service") == 4041


def test_payload_pid_gives_up_after_its_wait(monkeypatch):
    clock = iter([0.0, 0.0, 0.5, 1.5])
    monkeypatch.setattr(napi.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(napi.time, "sleep", lambda s: None)
    monkeypatch.setattr(napi, "cgroup_root", lambda service: None)
    assert napi.payload_pid("p71-p7.service", wait=1.0) == 0


def test_read_attr_and_veth_up_without_sysfs(tmp_path):
    (tmp_path / "mac0").mkdir()
    (tmp_path / "mac0" / "ifindex").write_text("garbage\n")
    assert napi.read_attr(str(tmp_path), "mac0", "ifindex") == -1
    _dev(tmp_path, "eth0", 5, 4)
    # Up and paired by index, but its class/net cannot be listed.
    assert napi.veth_up(str(tmp_path / "gone"), "eth0") == ("", 0)


def test_veth_up_when_the_listing_fails(tmp_path, monkeypatch):
    _dev(tmp_path, "mac0", 5, 4)
    def listdir(path):
        raise OSError(2, "gone")
    monkeypatch.setattr(napi.os, "listdir", listdir)
    assert napi.veth_up(str(tmp_path), "mac0") == ("", 0)


def test_ethtool_set_sends_the_value(monkeypatch):
    seen = {}
    def ioctl(fd, req, arg):
        seen["fd"], seen["req"], seen["len"] = fd, req, len(arg)
        seen["name"] = arg[:16].rstrip(b"\0")
    monkeypatch.setattr(napi.fcntl, "ioctl", ioctl)
    class Sock:
        def fileno(self):
            return 7
    napi.ethtool_set(Sock(), "mac0", napi.ETHTOOL_SGRO, 1)
    assert seen == {"fd": 7, "req": napi.SIOCETHTOOL, "len": 40, "name": b"mac0"}


def test_nl_attrs_stops_at_a_bad_length():
    assert napi.nl_attrs(struct.pack("HH", 2, 1) + b"\0" * 8) == {}


def test_genl_request_edge_cases():
    # One answer of a request that is not a dump.
    sock = FakeNetlink([_nlmsg(30, struct.pack("BBH", 1, 1, 0) + b"abcd")])
    assert napi.genl_request(sock, 30, napi.NLM_F_REQUEST, 3) == [b"abcd"]
    # An acknowledgement ends the request, a bad header the answer.
    sock = FakeNetlink([_nlmsg(napi.NLMSG_ERROR, struct.pack("i", 0))])
    assert napi.genl_request(sock, 30, napi.NLM_F_REQUEST, 3) == []
    sock = FakeNetlink([struct.pack("IHHII", 8, 30, 0, 1, 0)])
    assert napi.genl_request(sock, 30, napi.NLM_F_REQUEST, 3) == []


@pytest.fixture
def linux(monkeypatch):
    """The Linux names the tool uses, for a test run elsewhere (macOS)."""
    for mod, name, value in ((napi.socket, "AF_NETLINK", 16),
                             (napi.os, "CLONE_NEWNS", 0x20000),
                             (napi.os, "CLONE_NEWNET", 0x40000000),
                             (napi.os, "SCHED_FIFO", 1)):
        if not hasattr(mod, name):
            monkeypatch.setattr(mod, name, value, raising=False)
    for name in ("unshare", "setns", "sched_setaffinity", "sched_setscheduler"):
        if not hasattr(napi.os, name):
            monkeypatch.setattr(napi.os, name, None, raising=False)
    if not hasattr(napi.os, "sched_param"):
        class SchedParam:
            def __init__(self, sched_priority):
                self.sched_priority = sched_priority
        monkeypatch.setattr(napi.os, "sched_param", SchedParam, raising=False)


class FakeSocket(FakeNetlink):
    def __init__(self, answers):
        super().__init__(answers)
        self.bound = None

    def bind(self, addr):
        self.bound = addr

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _family(fid):
    return _nlmsg(30, struct.pack("BBH", 1, 1, 0)
                  + napi.nl_attr(napi.CTRL_ATTR_FAMILY_ID, struct.pack("H", fid)))


def test_napi_threads_asks_the_netdev_family(linux, monkeypatch):
    sock = FakeSocket([
        _family(29),
        _nlmsg(29, _napi(5, 4439)) + _nlmsg(29, _napi(2, 2628)),
        _nlmsg(napi.NLMSG_DONE, struct.pack("i", 0)),
    ])
    monkeypatch.setattr(napi.socket, "socket", lambda *a: sock)
    assert napi.napi_threads(5) == [4439]
    assert sock.bound == (0, 0)
    assert struct.unpack_from("H", sock.sent[1], 4)[0] == 29


def test_napi_threads_without_the_netdev_family(linux, monkeypatch):
    sock = FakeSocket([_nlmsg(30, struct.pack("BBH", 1, 1, 0))])
    monkeypatch.setattr(napi.socket, "socket", lambda *a: sock)
    with pytest.raises(OSError):
        napi.napi_threads(5)


class FakeLibc:
    def __init__(self, fail=None, fail_flags=None):
        self.calls, self.fail, self.fail_flags = [], fail, fail_flags

    def mount(self, source, target, fstype, flags, data):
        self.calls.append(("mount", source, target, fstype, flags))
        if self.fail_flags is not None:
            return -1 if flags == self.fail_flags else 0
        return -1 if target == self.fail else 0

    def umount2(self, target, flags):
        self.calls.append(("umount2", target, flags))
        return 0


def test_enter_mounts_a_sysfs_of_the_namespace(linux, monkeypatch, tmp_path):
    libc, seen = FakeLibc(), []
    monkeypatch.setattr(napi.ctypes, "CDLL", lambda *a, **k: libc)
    monkeypatch.setattr(napi.os, "unshare", lambda flags: seen.append(("unshare", flags)))
    monkeypatch.setattr(napi.os, "open", lambda path, flags: seen.append(("open", path)) or 9)
    monkeypatch.setattr(napi.os, "setns", lambda fd, flags: seen.append(("setns", fd, flags)))
    monkeypatch.setattr(napi.os, "close", lambda fd: seen.append(("close", fd)))
    mnt = tmp_path / "seapath-napi-x"
    monkeypatch.setattr(napi.tempfile, "mkdtemp", lambda prefix: str(mnt))
    monkeypatch.setattr(napi.os, "statvfs", lambda path: Statvfs(0))
    net, got, ro = napi.enter(4041)
    assert (net, got, ro) == (str(mnt / "class" / "net"), str(mnt), False)
    assert len(libc.calls) == 2
    assert seen == [("unshare", napi.os.CLONE_NEWNS), ("open", "/proc/4041/ns/net"),
                    ("setns", 9, napi.os.CLONE_NEWNET), ("close", 9)]
    assert libc.calls[0][2] == b"/" and libc.calls[0][4] == napi.MS_REC | napi.MS_PRIVATE
    assert libc.calls[1][1:4] == (b"sysfs", str(mnt).encode(), b"sysfs")


class Statvfs:
    def __init__(self, flag):
        self.f_flag = flag


def _enter_ro(monkeypatch, mnt, libc):
    monkeypatch.setattr(napi.ctypes, "CDLL", lambda *a, **k: libc)
    monkeypatch.setattr(napi.ctypes, "get_errno", lambda: 30)
    for name in ("unshare", "setns", "close"):
        monkeypatch.setattr(napi.os, name, lambda *a: None)
    monkeypatch.setattr(napi.os, "open", lambda path, flags: 9)
    monkeypatch.setattr(napi.tempfile, "mkdtemp", lambda prefix: str(mnt))
    monkeypatch.setattr(napi.os, "statvfs", lambda path: Statvfs(napi.os.ST_RDONLY))


def test_enter_makes_a_read_only_sysfs_writable(linux, monkeypatch, tmp_path):
    libc, mnt = FakeLibc(), tmp_path / "m"
    _enter_ro(monkeypatch, mnt, libc)
    net, got, ro = napi.enter(4041)
    assert ro is True
    assert libc.calls[2] == ("mount", None, str(mnt).encode(), None,
                             napi.MS_REMOUNT | napi.SYSFS_FLAGS)


def test_enter_leaves_when_the_sysfs_stays_read_only(linux, monkeypatch, tmp_path):
    libc, mnt = FakeLibc(fail_flags=napi.MS_REMOUNT | napi.SYSFS_FLAGS), tmp_path / "m"
    mnt.mkdir()
    _enter_ro(monkeypatch, mnt, libc)
    with pytest.raises(OSError):
        napi.enter(4041)
    assert libc.calls[-1] == ("umount2", str(mnt).encode(), napi.MNT_DETACH)
    assert not mnt.exists()


def test_enter_says_which_mount_failed(linux, monkeypatch):
    monkeypatch.setattr(napi.ctypes, "CDLL", lambda *a, **k: FakeLibc(fail=b"/"))
    monkeypatch.setattr(napi.ctypes, "get_errno", lambda: 1)
    monkeypatch.setattr(napi.os, "unshare", lambda flags: None)
    with pytest.raises(OSError) as exc:
        napi.enter(4041)
    assert "mount /" in str(exc.value)


def test_leave_unmounts_and_removes(monkeypatch, tmp_path):
    libc = FakeLibc()
    monkeypatch.setattr(napi.ctypes, "CDLL", lambda *a, **k: libc)
    mnt = tmp_path / "m"
    mnt.mkdir()
    assert napi.leave(str(mnt)) is True
    assert libc.calls == [("umount2", str(mnt).encode(), napi.MNT_DETACH)]
    assert not mnt.exists()
    napi.leave(str(mnt))  # already gone: said nowhere, nothing raised


def test_leave_puts_a_read_only_sysfs_back(monkeypatch, tmp_path):
    libc = FakeLibc()
    monkeypatch.setattr(napi.ctypes, "CDLL", lambda *a, **k: libc)
    assert napi.leave(str(tmp_path / "m"), True) is True
    assert libc.calls[0] == ("mount", None, str(tmp_path / "m").encode(), None,
                             napi.MS_REMOUNT | napi.MS_RDONLY | napi.SYSFS_FLAGS)
    libc = FakeLibc(fail_flags=napi.MS_REMOUNT | napi.MS_RDONLY | napi.SYSFS_FLAGS)
    monkeypatch.setattr(napi.ctypes, "CDLL", lambda *a, **k: libc)
    assert napi.leave(str(tmp_path / "m"), True) is False
    assert libc.calls[-1][0] == "umount2"


@pytest.fixture
def pair(tmp_path, monkeypatch):
    _dev(tmp_path, "pbf", 4, 5)
    _dev(tmp_path, "mac0", 5, 4)
    record = {"ethtool": []}
    monkeypatch.setattr(napi.socket, "socket", lambda *a: FakeSocket([]))
    monkeypatch.setattr(napi, "ethtool_set",
                        lambda s, dev, cmd, on: record["ethtool"].append((dev, cmd, on)))
    monkeypatch.setattr(napi.time, "sleep", lambda s: None)
    return tmp_path, record


def test_threaded_sets_the_features_and_the_mode(pair, monkeypatch):
    net, record = pair
    answers = iter([[], [4439]])
    monkeypatch.setattr(napi, "napi_threads", lambda index: next(answers))
    assert napi.threaded(str(net), "mac0") == ("pbf", [4439])
    assert record["ethtool"] == [("pbf", napi.ETHTOOL_STSO, 0),
                                 ("pbf", napi.ETHTOOL_SGSO, 0),
                                 ("mac0", napi.ETHTOOL_SGRO, 1)]
    assert (net / "mac0" / "threaded").read_text() == "1\n"


def test_threaded_waits_for_the_pair_then_gives_up(tmp_path, monkeypatch):
    _dev(tmp_path, "mac0", 2, 9)
    clock = iter([0.0, 0.0, 31.0])
    monkeypatch.setattr(napi.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(napi.time, "sleep", lambda s: None)
    with pytest.raises(OSError) as exc:
        napi.threaded(str(tmp_path), "mac0")
    assert "after 30 s" in str(exc.value)


def test_threaded_says_which_feature_failed(pair, monkeypatch):
    net, _record = pair
    def ethtool_set(s, dev, cmd, on):
        raise OSError(95, "Operation not supported")
    monkeypatch.setattr(napi, "ethtool_set", ethtool_set)
    with pytest.raises(OSError) as exc:
        napi.threaded(str(net), "mac0")
    assert str(exc.value) == "TSO of pbf: Operation not supported"


def test_threaded_without_a_thread(pair, monkeypatch):
    net, _record = pair
    clock = iter([0.0, 1.0, 2.0, 31.0])
    monkeypatch.setattr(napi.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(napi, "napi_threads", lambda index: [])
    with pytest.raises(OSError) as exc:
        napi.threaded(str(net), "mac0")
    assert str(exc.value) == "mac0 has no NAPI thread"


def test_schedule_places_each_thread(linux, monkeypatch):
    seen = []
    monkeypatch.setattr(napi.os, "sched_setaffinity",
                        lambda pid, cpus: seen.append(("aff", pid, cpus)))
    def setscheduler(pid, policy, param):
        if pid == 2:
            raise OSError(1, "Operation not permitted")
        seen.append(("fifo", pid, policy, param.sched_priority))
    monkeypatch.setattr(napi.os, "sched_setscheduler", setscheduler)
    assert napi.schedule([1, 2], [4]) == [2]
    assert seen == [("aff", 1, [4]), ("fifo", 1, napi.os.SCHED_FIFO, 51), ("aff", 2, [4])]
    seen.clear()
    assert napi.schedule([1], []) == []
    assert seen == [("fifo", 1, napi.os.SCHED_FIFO, 51)]
