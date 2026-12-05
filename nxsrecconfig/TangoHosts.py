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

""" checks if tango hosts, i.e. their database servers, respond

A DeviceProxy of a device of another tango host creates a Database
object of the host inside a process-wide lock of cppTango.
For a host which does not respond the constructor waits about 9 seconds
and all other DeviceProxy constructors of the process wait for it, see
https://gitlab.com/tango-controls/cppTango/-/work_items/1662 .
Therefore, the database servers of other tango hosts are probed with
plain sockets, i.e. without cppTango, before their devices are checked.
"""

import os
import socket
import struct
import threading
import time

#: (:obj:`float`) default timeout of probing a tango host in seconds
TANGO_HOST_TIMEOUT = 2.0

#: (:obj:`bytes`) object key of tango database servers
DATABASE_KEY = b"database"

#: (:obj:`str`) default tango database port
DEFAULT_PORT = 10000

#: (:obj:`dict` <:obj:`str`, :obj:`float`>) settings of tangoHostError,
#:    i.e. ``timeout`` of probing and ``cachetime`` of probe results
#:    in seconds, ``timeout`` 0 switches the probing off
SETTINGS = {"timeout": TANGO_HOST_TIMEOUT, "cachetime": 10.0}

#: (:obj:`dict` < (:obj:`str`, :obj:`int`), (:obj:`float`, :obj:`str`)>)
#:    cached probe results, i.e. (time, error message)
_CACHE = {}

#: (:class:`threading.Lock`) lock of probing with cache
_LOCK = threading.Lock()


def deviceTangoHost(device):
    """ provides the tango host of a device name

    :param device: device name, e.g. ``tango://<host>:<port>/a/b/c``,
                   ``<host>:<port>/a/b/c/attr`` or ``a/b/c``
    :type device: :obj:`str`
    :returns: (host, port) or None for the default tango host
              and for devices without database, i.e. ``#dbase=no``
    :rtype: (:obj:`str`, :obj:`int`)
    """
    if not device:
        return None
    name = str(device).strip()
    if "#dbase=no" in name.lower():
        return None
    if "://" in name:
        name = name.split("://", 1)[1]
    first = name.split("/", 1)[0]
    if ":" not in first or "/" not in name:
        return None
    host, port = first.rsplit(":", 1)
    try:
        port = int(port)
    except ValueError:
        return None
    if not host:
        return None
    return host.lower(), port


def defaultTangoHosts(tangohost=None):
    """ provides the default tango hosts, i.e. of TANGO_HOST

    :param tangohost: tango host string, e.g. ``h1:10000,h2:10000``,
                      the TANGO_HOST environment variable by default
    :type tangohost: :obj:`str`
    :returns: list of (host, port)
    :rtype: :obj:`list` < (:obj:`str`, :obj:`int`) >
    """
    if tangohost is None:
        tangohost = os.environ.get("TANGO_HOST", "")
        if not tangohost:
            # e.g. TANGO_HOST of /etc/tangorc
            try:
                import tango
                db = tango.Database()
                tangohost = "%s:%s" % (db.get_db_host(), db.get_db_port())
            except Exception:
                tangohost = ""
    hosts = []
    for elem in str(tangohost or "").split(","):
        elem = elem.strip()
        if not elem:
            continue
        host, _, port = elem.partition(":")
        try:
            port = int(port) if port else DEFAULT_PORT
        except ValueError:
            continue
        hosts.append((host.lower(), port))
    return hosts


def locateRequest(requestid=1, key=DATABASE_KEY):
    """ creates a GIOP 1.0 LocateRequest message

    :param requestid: request id
    :type requestid: :obj:`int`
    :param key: object key
    :type key: :obj:`bytes`
    :returns: message
    :rtype: :obj:`bytes`
    """
    body = struct.pack("<II", requestid, len(key)) + key
    # magic, GIOP 1.0, little endian, LocateRequest (3), body size
    return b"GIOP" + struct.pack("<BBBBI", 1, 0, 1, 3, len(body)) + body


def probeTangoHost(host, port, timeout=TANGO_HOST_TIMEOUT):
    """ checks if a tango database server responds

    It sends a GIOP LocateRequest of the database object and waits for
    a GIOP reply, so it detects also servers which accept connections
    but do not respond.

    :param host: host name
    :type host: :obj:`str`
    :param port: port
    :type port: :obj:`int`
    :param timeout: timeout in seconds
    :type timeout: :obj:`float`
    :returns: None if the server responds or an error message
    :rtype: :obj:`str`
    """
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout) as sck:
            sck.settimeout(max(0.01, timeout - (time.monotonic() - start)))
            sck.sendall(locateRequest())
            reply = b""
            while len(reply) < 4:
                data = sck.recv(12 - len(reply))
                if not data:
                    break
                reply += data
    except socket.timeout:
        return "Tango host %s:%s does not respond within %s s" % (
            host, port, timeout)
    except OSError as e:
        return "Tango host %s:%s is not reachable: %s" % (host, port, e)
    if not reply.startswith(b"GIOP"):
        return "Tango host %s:%s does not respond as a tango database" % (
            host, port)
    return None


def tangoHostError(device):
    """ checks if the tango host of a device responds, the results
    are cached for SETTINGS["cachetime"] seconds

    :param device: device or attribute name
    :type device: :obj:`str`
    :returns: None or an error message if the tango host of the device
              does not respond
    :rtype: :obj:`str`
    """
    timeout = SETTINGS.get("timeout") or 0
    if timeout <= 0:
        return None
    hostport = deviceTangoHost(device)
    if hostport is None:
        return None
    with _LOCK:
        now = time.monotonic()
        cached = _CACHE.get(hostport)
        if cached is not None and \
                now - cached[0] < SETTINGS.get("cachetime", 0):
            return cached[1]
        error = probeTangoHost(hostport[0], hostport[1], timeout)
        _CACHE[hostport] = (time.monotonic(), error)
        return error


def unreachableTangoHosts(hosts, timeout=TANGO_HOST_TIMEOUT):
    """ probes tango hosts in parallel

    :param hosts: list of (host, port)
    :type hosts: :obj:`list` < (:obj:`str`, :obj:`int`) >
    :param timeout: timeout in seconds
    :type timeout: :obj:`float`
    :returns: error messages of hosts which do not respond
    :rtype: :obj:`dict` < (:obj:`str`, :obj:`int`), :obj:`str`>
    """
    results = {}

    def probe(hostport):
        results[hostport] = probeTangoHost(
            hostport[0], hostport[1], timeout)

    threads = []
    for hostport in set(hosts):
        thd = threading.Thread(target=probe, args=(hostport,), daemon=True)
        threads.append(thd)
        thd.start()
    for thd in threads:
        # name resolution is not limited by the socket timeout
        thd.join(timeout + 1.0)
    failed = {}
    for hostport in set(hosts):
        if hostport not in results:
            failed[hostport] = "Tango host %s:%s does not respond " \
                "within %s s" % (hostport[0], hostport[1], timeout)
        elif results[hostport]:
            failed[hostport] = results[hostport]
    return failed
