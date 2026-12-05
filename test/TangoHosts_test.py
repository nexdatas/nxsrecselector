#!/usr/bin/env python
#   This file is part of nxsrecconfig - NeXus Sardana Recorder Settings
#
#    Copyright (C) 2014-2026 DESY, Jan Kotanski <jkotan@mail.desy.de>
#
#    nexdatas is free software: you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation, either version 3 of the License, or
#    (at your option) any later version.
#
#    nexdatas is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with nexdatas.  If not, see <http://www.gnu.org/licenses/>.
#
# \file TangoHosts_test.py
# unittests for probing tango hosts before checking their devices
#
import socket
import struct
import threading
import time
import unittest

import tango

from nxsrecconfig.TangoHosts import (
    deviceTangoHost,
    defaultTangoHosts,
    locateRequest,
    probeTangoHost,
    unreachableTangoHosts,
    tangoHostError,
)
from nxsrecconfig import TangoHosts
from nxsrecconfig.Utils import TangoUtils, PoolUtils
from nxsrecconfig.WriterConfiguration import channelValueDType
from nxsrecconfig.ScanBackend import ScanBackend
from nxsrecconfig.CheckerThread import TangoDSItem, CheckerItem


class FakeServer(object):
    """ local tcp server which replies to GIOP messages or keeps silent
    """

    def __init__(self, reply=True):
        self.reply = reply
        self.requests = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.connections = []
        self.running = True
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        self.sock.settimeout(0.1)
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.connections.append(conn)
            if self.reply:
                self.requests.append(conn.recv(1024))
                # GIOP 1.0 LocateReply, OBJECT_HERE
                body = struct.pack("<II", 1, 1)
                conn.sendall(
                    b"GIOP" + struct.pack("<BBBBI", 1, 0, 1, 4, len(body))
                    + body)

    def close(self):
        self.running = False
        self.thread.join()
        for conn in self.connections:
            conn.close()
        self.sock.close()


def closedPort():
    """ provides a local port without a server
    """
    sck = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sck.bind(("127.0.0.1", 0))
    port = sck.getsockname()[1]
    sck.close()
    return port


class TangoHostsTest(unittest.TestCase):

    def setUp(self):
        self.settings = dict(TangoHosts.SETTINGS)
        TangoHosts._CACHE.clear()

    def tearDown(self):
        TangoHosts.SETTINGS.clear()
        TangoHosts.SETTINGS.update(self.settings)
        TangoHosts._CACHE.clear()

    def test_device_tango_host(self):
        cases = [
            ("haso:10000/p09/dev/1", ("haso", 10000)),
            ("haso:10000/p09/dev/1/Value", ("haso", 10000)),
            ("tango://HASO.desy.de:10001/p09/dev/1", ("haso.desy.de", 10001)),
            ("tango://haso:10000/expchan/ctrl/1", ("haso", 10000)),
            ("p09/dev/1", None),
            ("p09/dev/1/Value", None),
            ("mot01", None),
            ("", None),
            (None, None),
            ("haso:10000/p09/dev/1#dbase=no", None),
            ("tango://haso:10000/p09/dev/1#dbase=no", None),
            ("haso:abc/p09/dev/1", None),
            (":10000/p09/dev/1", None),
        ]
        for device, hostport in cases:
            self.assertEqual(deviceTangoHost(device), hostport, device)

    def test_default_tango_hosts(self):
        self.assertEqual(defaultTangoHosts("haso:10000"), [("haso", 10000)])
        self.assertEqual(
            defaultTangoHosts("h1:10000, H2:10001"),
            [("h1", 10000), ("h2", 10001)])
        self.assertEqual(defaultTangoHosts("haso"), [("haso", 10000)])
        self.assertEqual(defaultTangoHosts("haso:x"), [])

    def test_locate_request(self):
        msg = locateRequest(7)
        self.assertEqual(msg[:4], b"GIOP")
        self.assertEqual(msg[4:8], b"\x01\x00\x01\x03")
        size = struct.unpack("<I", msg[8:12])[0]
        self.assertEqual(size, len(msg) - 12)
        self.assertEqual(struct.unpack("<II", msg[12:20]), (7, 8))
        self.assertEqual(msg[20:], b"database")

    def test_probe(self):
        server = FakeServer(reply=True)
        silent = FakeServer(reply=False)
        try:
            self.assertEqual(
                probeTangoHost("127.0.0.1", server.port, 1.0), None)
            self.assertEqual(server.requests[0], locateRequest())

            start = time.monotonic()
            msg = probeTangoHost("127.0.0.1", silent.port, 0.3)
            self.assertTrue(time.monotonic() - start < 1.0)
            self.assertTrue("does not respond within 0.3 s" in msg, msg)

            msg = probeTangoHost("127.0.0.1", closedPort(), 0.3)
            self.assertTrue("is not reachable" in msg, msg)
            msg = probeTangoHost("no-such-host.invalid", 10000, 0.3)
            self.assertTrue("is not reachable" in msg, msg)
        finally:
            server.close()
            silent.close()

    def test_unreachable_tango_hosts(self):
        server = FakeServer(reply=True)
        silents = [FakeServer(reply=False) for _ in range(3)]
        try:
            hosts = [("127.0.0.1", server.port)] + \
                [("127.0.0.1", sl.port) for sl in silents]
            start = time.monotonic()
            failed = unreachableTangoHosts(hosts * 2, 0.5)
            # hosts are probed in parallel
            self.assertTrue(time.monotonic() - start < 1.2)
            self.assertEqual(sorted(failed.keys()), sorted(hosts[1:]))
        finally:
            server.close()
            for sl in silents:
                sl.close()

    def test_skip_unreachable_tango_hosts(self):
        server = FakeServer(reply=True)
        silent = FakeServer(reply=False)
        try:
            good = "127.0.0.1:%s" % server.port
            bad = "127.0.0.1:%s" % silent.port
            items = []
            # devices of the default tango host
            items.append(CheckerItem("local"))
            items[-1].append(TangoDSItem("ds1", "p09/dev/1", "Value"))
            items[-1].append(TangoDSItem("mot01"))
            # a responding tango host
            items.append(CheckerItem("remote"))
            items[-1].append(TangoDSItem("ds2", good + "/p09/dev/2", "Value"))
            # a tango host which does not respond
            items.append(CheckerItem("dead"))
            items[-1].append(TangoDSItem("ds3", "p09/dev/3", "Value"))
            items[-1].append(TangoDSItem("ds4", bad + "/p09/dev/4", "Data"))
            items.append(CheckerItem("deadchannel"))
            items[-1].append(TangoDSItem("tango://%s/expchan/c/1" % bad))

            backend = ScanBackend(0)
            backend.tangoHostTimeout = 0.3
            backend._ScanBackend__defaultTangoHosts = [("haso", 10000)]
            reachable = backend.skipUnreachableTangoHosts(items)
            self.assertEqual([it.name for it in reachable],
                             ["local", "remote"])
            for it in reachable:
                self.assertEqual(it.errords, None)
                self.assertTrue(it.active)
            dead = items[2]
            self.assertEqual(dead.errords,
                             "ds4 [%s/p09/dev/4/Data]" % bad)
            self.assertTrue("does not respond" in dead.message)
            self.assertFalse(dead.active)
            self.assertEqual(items[3].errords,
                             "tango://%s/expchan/c/1" % bad)
            self.assertFalse(items[3].active)

            # the default tango host is not probed
            backend._ScanBackend__defaultTangoHosts = [
                ("127.0.0.1", silent.port)]
            for it in items:
                it.errords, it.message, it.active = None, None, True
            self.assertEqual(len(backend.skipUnreachableTangoHosts(items)),
                             4)

            # switched off
            backend.tangoHostTimeout = 0
            backend._ScanBackend__defaultTangoHosts = [("haso", 10000)]
            self.assertEqual(len(backend.skipUnreachableTangoHosts(items)),
                             4)
        finally:
            server.close()
            silent.close()

    def test_tango_host_error(self):
        server = FakeServer(reply=True)
        silent = FakeServer(reply=False)
        try:
            TangoHosts.SETTINGS["timeout"] = 0.3
            TangoHosts.SETTINGS["cachetime"] = 10.0
            good = "127.0.0.1:%s/p09/dev/1/Value" % server.port
            bad = "127.0.0.1:%s/p09/dev/1/Value" % silent.port
            self.assertEqual(tangoHostError("p09/dev/1/Value"), None)
            self.assertEqual(tangoHostError(good), None)
            start = time.monotonic()
            self.assertTrue("does not respond" in tangoHostError(bad))
            self.assertTrue(time.monotonic() - start < 1.0)
            # cached results
            nrequests = len(server.requests)
            start = time.monotonic()
            self.assertTrue("does not respond" in tangoHostError(bad))
            self.assertEqual(tangoHostError(good), None)
            self.assertTrue(time.monotonic() - start < 0.1)
            self.assertEqual(len(server.requests), nrequests)
            # expired cache
            TangoHosts.SETTINGS["cachetime"] = 0
            self.assertEqual(tangoHostError(good), None)
            self.assertEqual(len(server.requests), nrequests + 1)
            # switched off
            TangoHosts.SETTINGS["timeout"] = 0
            self.assertEqual(tangoHostError(bad), None)
        finally:
            server.close()
            silent.close()

    def test_get_shape_type_unit(self):
        silent = FakeServer(reply=False)
        try:
            TangoHosts.SETTINGS["timeout"] = 0.3
            source = "127.0.0.1:%s/p09/dev/1/Value" % silent.port
            start = time.monotonic()
            with self.assertRaises(tango.DevFailed) as cm:
                TangoUtils.getShapeTypeUnit(source)
            self.assertTrue("does not respond" in str(cm.exception))
            # without the cppTango delay of about 9 s
            self.assertTrue(time.monotonic() - start < 2.0)
        finally:
            silent.close()

    def test_skip_proxies(self):
        silent = FakeServer(reply=False)
        try:
            TangoHosts.SETTINGS["timeout"] = 0.3
            dev = "127.0.0.1:%s/expchan/ctrl/1" % silent.port
            start = time.monotonic()
            self.assertEqual(PoolUtils.getSource(dev), None)
            self.assertEqual(PoolUtils.getSource("tango://" + dev), None)
            self.assertEqual(channelValueDType("tango://" + dev), None)
            self.assertEqual(TangoUtils.getProxies([dev]), [])
            # without the cppTango delay of about 9 s per proxy
            self.assertTrue(time.monotonic() - start < 2.0)
        finally:
            silent.close()

    def test_property(self):
        try:
            from nxsrecconfig.NXSConfig import NXSRecSelectorClass
        except Exception as e:
            self.skipTest(str(e))
        prop = NXSRecSelectorClass.device_property_list["TangoHostTimeout"]
        self.assertEqual(prop[2], [2.0])


if __name__ == '__main__':
    unittest.main()
