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

""" NeXus structure of selector profiles in BLISS HDF5 mappings

BLISS describes its scan files by h5maps of :mod:`blissdata`, generated
by ``scan_info_to_h5map`` of :mod:`blisswriter` at the start and at the
end of each scan.  The hook of this module adds the STEP fields of the
NeXus configuration, at their NeXus paths, to the scan entry as soft
links to the datasets written by BLISS, i.e. the scan file has the NeXus
structure of the profile as with NXSDataWriter, and the BLISS one.

The hook is added by ``add_h5map_hook`` of :mod:`bliss.scanning.h5map_hooks`
if BLISS provides it.  Otherwise ``scan_info_to_h5map`` of
:mod:`bliss.scanning.scan` is wrapped by the hook.

The STEP fields are provided by
:class:`nxsrecconfig.BlissScanMeta.NXSScanMeta` registered with
``links=True``, which also provides INIT and FINAL fields::

    from nxsrecconfig.BlissScanMeta import NXSScanMeta
    nxsmeta = NXSScanMeta("p09/nxsrecselector/1")
    nxsmeta.register(links=True)

Overlays are trees of h5map-like dictionaries with groups and
``{"type": "step", "stream": <stream name>}`` items.

BLISS stores values of the scan metadata, i.e. of INIT and FINAL fields,
as int64, float64, bool or str.  The hook replaces them by typed h5map
items of the profile, e.g. float32 or uint8, if the values are the same,
and reports fields which BLISS provides itself.  The hook needs BLISS with
h5maps, i.e. blissdata >= 2.1, older versions are not changed.
"""

import base64
import copy
import logging
import posixpath

import numpy

from .BlissBackend import channelName
from .BlissDataSources import CONTROLLER
from .Utils import STEP_ATTRIBUTES


#: (:obj:`list` <:class:`NXSH5MapHook`>) installed hook
_HOOK = []


#: (:obj:`set` <:obj:`str`>) types of h5map items which are not datasets
#:   given by their values
H5TYPES = {"group", "dataset", "external_binary_dataset", "soft_link",
           "external_link", "virtual_dataset"}

#: (:obj:`set` <:obj:`str`>) dtypes of untyped h5map values, i.e. dtypes
#:   which BLISS keeps for values of the scan metadata
RAW_DTYPES = {"int64", "float64", "bool"}

#: (:obj:`set` <:obj:`str`>) types of typed h5map data items
TYPED_ITEMS = {"inline", "inline_b64"}

#: (:obj:`list` <:obj:`str`>) attributes of STEP fields which are not
#:   added to h5maps, i.e. the NeXus type of the profile, BLISS sets
#:   the dtype of the data
SKIP_ATTRIBUTES = ["type"]

#: (:obj:`str`) group of logs of the NeXus profile in NXentry groups
LOGS_GROUP = "nexus_logs"

#: (:obj:`str`) group of the configuration logs in :data:`LOGS_GROUP`
LOGS_CONFIGURATION = "configuration"


def fieldAttributes(item):
    """ provides attributes of a field of the profile for BLISS datasets

    Attributes of nexdatas, e.g. ``nexdatas_source``, and the NeXus type
    are skipped.

    :param item: h5map dataset
    :type item: :obj:`dict` <:obj:`str`, `any`>
    :returns: attribute values by names
    :rtype: :obj:`dict` <:obj:`str`, `any`>
    """
    attributes = {}
    for aname, avalue in (item.get("attributes") or {}).items() \
            if isinstance(item, dict) else []:
        if aname.startswith("nexdatas_") or aname in SKIP_ATTRIBUTES:
            continue
        avalue = attributeValue(avalue)
        if avalue is not None:
            attributes[aname] = avalue
    return attributes


def _get(item, key, default=None):
    """ provides a field of an h5map item, i.e. a dictionary or a model

    :param item: h5map item
    :type item: :obj:`dict` or :class:`pydantic.BaseModel`
    :param key: field name
    :type key: :obj:`str`
    :param default: default value
    :type default: `any`
    :returns: field value
    :rtype: `any`
    """
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def itemType(item):
    """ provides the type of an h5map item

    Datasets without attributes can be given by their values.

    :param item: h5map item
    :type item: :obj:`dict` or :class:`pydantic.BaseModel` or `any`
    :returns: item type, e.g. ``group``, ``dataset`` or ``soft_link``
    :rtype: :obj:`str`
    """
    tp = _get(item, "type") if isinstance(item, dict) or \
        hasattr(item, "type") else None
    return tp if tp in H5TYPES else "dataset"


def attributeValue(value):
    """ provides a plain value of an h5map attribute

    :param value: h5map attribute value
    :type value: `any`
    :returns: plain value
    :rtype: `any`
    """
    if hasattr(value, "root"):
        value = value.root
    elif hasattr(value, "value") and not isinstance(value, dict):
        value = value.value
    if isinstance(value, dict):
        value = value.get("value")
    if isinstance(value, numpy.ndarray):
        value = value.item() if value.size == 1 else value.tolist()
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    if isinstance(value, bytes):
        value = value.decode()
    return value


def streamNames(channels, controller=CONTROLLER):
    """ provides stream names of selector channels and datasources

    :param channels: full names of BLISS scan channels
    :type channels: :obj:`list` <:obj:`str`>
    :param controller: name of the datasource counter controller
    :type controller: :obj:`str`
    :returns: stream names by selector names
    :rtype: :obj:`dict` <:obj:`str`, :obj:`str`>
    """
    names = {}
    for fullname in channels or []:
        fullname = str(fullname)
        names.setdefault(channelName(fullname), fullname)
    for fullname in channels or []:
        fullname = str(fullname)
        prefix, _, short = fullname.rpartition(":")
        if prefix in ("axis", controller) and short:
            # motors and datasource counters keep their names
            names[channelName(short)] = fullname
    return names


def stepOverlay(h5map):
    """ provides the overlay of STEP stream fields of NXentry groups

    Links to STEP fields are STEP fields of the same streams.

    :param h5map: h5map of a file root exported by the nxstools
                  h5map writer with stream names of STEP fields
    :type h5map: :obj:`dict` <:obj:`str`, `any`>
    :returns: overlay of the entry content, None without STEP fields
    :rtype: :obj:`dict` <:obj:`str`, `any`>
    """
    overlay = None
    for name, child in (h5map.get("children") or {}).items():
        if child.get("type") != "group" or attributeValue(
                (child.get("attributes") or {}).get("NX_class")) \
                != "NXentry":
            continue
        streams = {}
        _streamFields(child, "", streams)
        if not streams:
            continue
        tree = _streamTree(child, "/%s" % name, "", streams)
        if tree is not None:
            if overlay is None:
                overlay = {"type": "group", "attributes": {},
                           "children": {}}
            overlay["children"].update(tree["children"])
    return overlay


def _streamValue(item):
    """ provides the stream name of an h5map item

    :param item: h5map item
    :type item: :obj:`dict` or :class:`pydantic.BaseModel` or `any`
    :returns: stream name or None
    :rtype: :obj:`str`
    """
    if itemType(item) != "dataset":
        return None
    value = item
    if _get(item, "type") == "dataset":
        value = _get(item, "value")
    if (isinstance(value, dict) or hasattr(value, "type")) and \
       _get(value, "type") == "stream":
        return _get(value, "stream")
    return None


def _streamFields(group, path, streams):
    """ collects stream fields of a group

    :param group: h5map group
    :type group: :obj:`dict` <:obj:`str`, `any`>
    :param path: group path relative to the entry
    :type path: :obj:`str`
    :param streams: stream names by field paths relative to the entry
    :type streams: :obj:`dict` <:obj:`str`, :obj:`str`>
    """
    for name, child in (group.get("children") or {}).items():
        cpath = "%s/%s" % (path, name) if path else name
        if child.get("type") == "group":
            _streamFields(child, cpath, streams)
        else:
            stream = _streamValue(child)
            if stream:
                streams[cpath] = stream


def _streamTree(group, entry, path, streams):
    """ provides groups, stream fields and links to them of a group

    :param group: h5map group
    :type group: :obj:`dict` <:obj:`str`, `any`>
    :param entry: absolute entry path
    :type entry: :obj:`str`
    :param path: group path relative to the entry
    :type path: :obj:`str`
    :param streams: stream names by field paths relative to the entry
    :type streams: :obj:`dict` <:obj:`str`, :obj:`str`>
    :returns: overlay group or None without stream fields
    :rtype: :obj:`dict` <:obj:`str`, `any`>
    """
    children = {}
    for name, child in (group.get("children") or {}).items():
        cpath = "%s/%s" % (path, name) if path else name
        tp = child.get("type")
        if tp == "group":
            tree = _streamTree(child, entry, cpath, streams)
            if tree is not None:
                children[name] = tree
        elif tp == "soft_link":
            target = posixpath.normpath(posixpath.join(
                entry, path, str(child.get("target_path"))))
            prefix = entry.rstrip("/") + "/"
            if target.startswith(prefix) and \
               target[len(prefix):] in streams:
                children[name] = {"type": "step",
                                  "stream": streams[target[len(prefix):]],
                                  "link": True}
        elif cpath in streams:
            children[name] = {"type": "step", "stream": streams[cpath]}
            attributes = fieldAttributes(child)
            if attributes:
                children[name]["attributes"] = attributes
    if not children:
        return None
    attributes = {}
    for aname, avalue in (group.get("attributes") or {}).items():
        avalue = attributeValue(avalue)
        if avalue is not None:
            attributes[aname] = avalue
    return {"type": "group", "attributes": attributes, "children": children}


def entryFields(h5map):
    """ provides values of datasets and attributes of NXentry groups

    The values are h5map data items, e.g. typed ``inline`` items,
    of datasets which are not streams or virtual datasets.

    :param h5map: h5map of a file root exported by the nxstools h5map writer
    :type h5map: :obj:`dict` <:obj:`str`, `any`>
    :returns: data items by paths relative to the entries, attributes
              with ``<path>@<name>`` keys
    :rtype: :obj:`dict` <:obj:`str`, `any`>
    """
    fields = {}
    for child in (h5map.get("children") or {}).values():
        if child.get("type") == "group" and attributeValue(
                (child.get("attributes") or {}).get("NX_class")) \
                == "NXentry":
            _collectFields(child, "", fields)
    return fields


def _collectFields(group, path, fields):
    """ collects values of datasets and attributes of a group

    :param group: h5map group
    :type group: :obj:`dict` <:obj:`str`, `any`>
    :param path: group path relative to the entry
    :type path: :obj:`str`
    :param fields: data items by paths relative to the entry
    :type fields: :obj:`dict` <:obj:`str`, `any`>
    """
    if path:
        # attributes of the entry are not exported
        for aname, avalue in (group.get("attributes") or {}).items():
            fields["%s@%s" % (path, aname)] = avalue
    for name, child in (group.get("children") or {}).items():
        cpath = "%s/%s" % (path, name) if path else name
        tp = child.get("type") if isinstance(child, dict) else None
        if tp == "group":
            _collectFields(child, cpath, fields)
        elif tp == "dataset" or tp not in H5TYPES:
            value = child.get("value") if tp == "dataset" else child
            if not isinstance(value, dict) or value.get("type") in \
                    TYPED_ITEMS:
                fields[cpath] = value
            if tp == "dataset":
                for aname, avalue in (child.get("attributes") or {}).items():
                    fields["%s@%s" % (cpath, aname)] = avalue


def dataArray(item):
    """ provides the value of an h5map data item

    :param item: h5map data item, i.e. a value, a dictionary or a model
    :type item: `any`
    :returns: value or None if it is not given by the item
    :rtype: :class:`numpy.ndarray`
    """
    try:
        if item is None:
            return None
        if isinstance(item, dict):
            tp = item.get("type")
            if tp == "inline":
                return numpy.array(item.get("value"), dtype=item["dtype"])
            if tp == "inline_b64":
                value = item.get("value")
                if isinstance(value, str):
                    value = base64.b64decode(value)
                array = numpy.frombuffer(value, dtype=item["dtype"])
                shape = item.get("shape")
                return array.reshape(shape) if shape is not None else array
            if tp == "dataset":
                return dataArray(item.get("value"))
            return None
        if hasattr(item, "decode") and not isinstance(item, bytes):
            return numpy.asarray(item.decode())
        if getattr(item, "type", None) == "dataset":
            return dataArray(item.value)
        if hasattr(item, "root"):
            return numpy.asarray(item.root)
        if hasattr(item, "type"):
            return None
        return numpy.asarray(item)
    except Exception:
        return None


def sameValues(first, second):
    """ checks if two values are equal

    :param first: first value
    :type first: :class:`numpy.ndarray`
    :param second: second value
    :type second: :class:`numpy.ndarray`
    :returns: True if the values are equal
    :rtype: :obj:`bool`
    """
    def plain(array):
        if array.dtype.kind == "S":
            return numpy.char.decode(array)
        if array.dtype.kind == "O":
            return numpy.array(
                [it.decode() if isinstance(it, bytes) else it
                 for it in array.ravel()]).reshape(array.shape)
        return array
    try:
        first, second = plain(first), plain(second)
        if first.shape != second.shape:
            return False
        return bool(numpy.array_equal(first, second))
    except Exception:
        return False


def typedItem(item):
    """ checks if an h5map data item has a dtype which BLISS does not keep

    :param item: h5map data item
    :type item: `any`
    :returns: True for numerical typed items of dtypes not kept by BLISS
    :rtype: :obj:`bool`
    """
    if not isinstance(item, dict) or item.get("type") not in TYPED_ITEMS:
        return False
    try:
        dtype = numpy.dtype(item.get("dtype"))
    except Exception:
        return False
    return dtype.kind in "biuf" and dtype.name not in RAW_DTYPES


def itemPaths(group, path=""):
    """ provides paths of streams and of other datasets of an h5map group

    :param group: h5map group
    :type group: :obj:`dict` or :class:`pydantic.BaseModel`
    :param path: group path
    :type path: :obj:`str`
    :returns: dataset paths by stream names, paths of other datasets
    :rtype: (:obj:`dict` <:obj:`str`, :obj:`str`>,
             :obj:`list` <:obj:`str`>)
    """
    streams = {}
    datasets = []

    def add(stream, spath):
        if stream not in streams or \
           len(spath.split("/")) < len(streams[stream].split("/")):
            streams[stream] = spath

    for name, child in (_get(group, "children") or {}).items():
        cpath = "%s/%s" % (path, name)
        tp = itemType(child)
        if tp == "group":
            cstreams, cdatasets = itemPaths(child, cpath)
            for stream, spath in cstreams.items():
                add(stream, spath)
            datasets.extend(cdatasets)
        elif tp in ("dataset", "virtual_dataset", "external_binary_dataset"):
            stream = _streamValue(child)
            if stream:
                add(stream, cpath)
            else:
                datasets.append(cpath)
    return streams, datasets


def targetPath(stream, streams, datasets):
    """ provides the path of a BLISS dataset of a stream

    Datasets of streams are looked for first, then datasets of the
    stream controller with the stream short name, e.g. string datasource
    values stored as scan metadata of the datasource counter controller.

    :param stream: stream name
    :type stream: :obj:`str`
    :param streams: dataset paths by stream names
    :type streams: :obj:`dict` <:obj:`str`, :obj:`str`>
    :param datasets: paths of other datasets
    :type datasets: :obj:`list` <:obj:`str`>
    :returns: dataset path or None
    :rtype: :obj:`str`
    """
    if stream in streams:
        return streams[stream]
    controller, _, short = stream.rpartition(":")
    if controller and short:
        suffix = "/%s/%s" % (controller.split(":")[-1], short)
        found = sorted((path for path in datasets if path.endswith(suffix)),
                       key=lambda path: len(path.split("/")))
        if found:
            return found[0]
    return None


class DictItems(object):

    """ creates h5map items as dictionaries
    """

    def group(self, attributes):
        """ creates a group

        :param attributes: group attributes
        :type attributes: :obj:`dict` <:obj:`str`, `any`>
        :returns: h5map group
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        return {"type": "group", "attributes": dict(attributes),
                "children": {}}

    def link(self, target):
        """ creates a soft link

        :param target: target path
        :type target: :obj:`str`
        :returns: h5map soft link
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        return {"type": "soft_link", "target_path": target}

    def attribute(self, value):
        """ creates an attribute value

        :param value: attribute value
        :type value: `any`
        :returns: h5map attribute value
        :rtype: `any`
        """
        return value

    def dataset(self, stream, attributes):
        """ creates a dataset of a stream

        :param stream: stream name
        :type stream: :obj:`str`
        :param attributes: dataset attributes
        :type attributes: :obj:`dict` <:obj:`str`, `any`>
        :returns: h5map dataset
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        return {"type": "dataset", "attributes": dict(attributes),
                "value": {"type": "stream", "stream": stream}}

    def data(self, item):
        """ creates a typed data item

        :param item: h5map data item as a dictionary
        :type item: :obj:`dict` <:obj:`str`, `any`>
        :returns: h5map data item
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        return copy.deepcopy(item)

    def string(self, value, attributes):
        """ creates a dataset of a string

        :param value: string value
        :type value: :obj:`str`
        :param attributes: dataset attributes
        :type attributes: :obj:`dict` <:obj:`str`, `any`>
        :returns: h5map dataset
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        return {"type": "dataset", "attributes": dict(attributes),
                "value": str(value)}


class ModelItems(object):

    """ creates h5map items as :mod:`blissdata.h5map` models
    """

    def __init__(self, module=None):
        """ constructor

        :param module: h5map model module, :mod:`blissdata.h5map` if None
        :type module: :obj:`module`
        """
        if module is None:
            from blissdata import h5map as module
        #: (:obj:`module`) h5map model module
        self.module = module

    def group(self, attributes):
        """ creates a group

        :param attributes: group attributes
        :type attributes: :obj:`dict` <:obj:`str`, `any`>
        :returns: h5map group
        :rtype: :class:`blissdata.h5map.Group`
        """
        return self.module.Group(
            attributes={key: self.module.InlineRaw(value)
                        for key, value in attributes.items()},
            children={})

    def link(self, target):
        """ creates a soft link

        :param target: target path
        :type target: :obj:`str`
        :returns: h5map soft link
        :rtype: :class:`blissdata.h5map.SoftLink`
        """
        return self.module.SoftLink(target_path=target)

    def attribute(self, value):
        """ creates an attribute value

        :param value: attribute value
        :type value: `any`
        :returns: h5map attribute value
        :rtype: :class:`blissdata.h5map.InlineRaw`
        """
        return self.module.InlineRaw(value)

    def dataset(self, stream, attributes):
        """ creates a dataset of a stream

        :param stream: stream name
        :type stream: :obj:`str`
        :param attributes: dataset attributes
        :type attributes: :obj:`dict` <:obj:`str`, `any`>
        :returns: h5map dataset
        :rtype: :class:`blissdata.h5map.Dataset`
        """
        return self.module.Dataset(
            value=self.module.Stream(stream=stream),
            attributes={key: self.module.InlineRaw(value)
                        for key, value in attributes.items()})

    def data(self, item):
        """ creates a typed data item

        :param item: h5map data item as a dictionary
        :type item: :obj:`dict` <:obj:`str`, `any`>
        :returns: h5map data item
        :rtype: :class:`blissdata.h5map.Inline` or
                :class:`blissdata.h5map.InlineBase64`
        """
        adapter = getattr(self.module, "DataItem", None)
        if adapter is not None:
            return adapter.validate_python(item)
        if item.get("type") == "inline":
            return self.module.Inline(**item)
        return self.module.InlineBase64(**item)

    def string(self, value, attributes):
        """ creates a dataset of a string

        :param value: string value
        :type value: :obj:`str`
        :param attributes: dataset attributes
        :type attributes: :obj:`dict` <:obj:`str`, `any`>
        :returns: h5map dataset
        :rtype: :class:`blissdata.h5map.Dataset`
        """
        return self.module.Dataset(
            value=self.module.InlineRaw(str(value)),
            attributes={key: self.module.InlineRaw(val)
                        for key, val in attributes.items()})


def findItem(root, path):
    """ finds an item of an h5map

    :param root: h5map of a file root
    :type root: :obj:`dict` or :class:`blissdata.h5map.Group`
    :param path: absolute item path
    :type path: :obj:`str`
    :returns: (parent children, name, item) or Nones
    :rtype: (:obj:`dict`, :obj:`str`, `any`)
    """
    parent, name, node = None, None, root
    for nm in [nm for nm in str(path).split("/") if nm]:
        children = _get(node, "children") \
            if node is not None and itemType(node) == "group" else None
        if not children or nm not in children:
            return None, None, None
        parent, name, node = children, nm, children[nm]
    return parent, name, node


def itemStream(item):
    """ provides the stream of an h5map dataset

    :param item: h5map item
    :type item: `any`
    :returns: stream name or None
    :rtype: :obj:`str`
    """
    if item is None or itemType(item) != "dataset":
        return None
    value = _get(item, "value") if _get(item, "type") == "dataset" \
        else item
    if _get(value, "type") == "stream":
        return _get(value, "stream")
    return None


def addAttributes(root, path, attributes, log=None, items=None,
                  reported=None):
    """ adds attributes of a profile field to a BLISS dataset

    Existing attributes are kept, different values are reported.

    :param root: h5map of a file root
    :type root: :obj:`dict` or :class:`blissdata.h5map.Group`
    :param path: absolute dataset path
    :type path: :obj:`str`
    :param attributes: attribute values by names
    :type attributes: :obj:`dict` <:obj:`str`, `any`>
    :param log: logger
    :type log: :class:`logging.Logger`
    :param items: item factory, :class:`DictItems` if None
    :type items: :class:`DictItems` or :class:`ModelItems`
    :param reported: already reported attributes
    :type reported: :obj:`set` <:obj:`str`>
    :returns: number of added attributes
    :rtype: :obj:`int`
    """
    items = items or DictItems()
    reported = reported if reported is not None else set()
    parent, name, node = findItem(root, path)
    if node is None or itemType(node) != "dataset" or not attributes:
        return 0
    if _get(node, "type") != "dataset":
        if not isinstance(parent, dict) or hasattr(node, "model_dump"):
            return 0
        # a dataset given by its value
        node = {"type": "dataset", "attributes": {}, "value": node}
        parent[name] = node
    attrs = _get(node, "attributes")
    if attrs is None:
        return 0
    added = 0
    for aname, avalue in attributes.items():
        if aname in attrs:
            theirs = dataArray(attrs[aname])
            if theirs is None or not sameValues(
                    numpy.asarray(avalue), theirs):
                key = "%s@%s" % (path, aname)
                if log and key not in reported:
                    log.warning(
                        "nxsrecconfig: %s of the NeXus profile is not "
                        "written, BLISS provides it" % key)
                reported.add(key)
            continue
        try:
            attrs[aname] = items.attribute(avalue)
            added += 1
        except Exception as e:
            if log:
                log.debug("nxsrecconfig: %s@%s: %s" % (path, aname, e))
    return added


def applyOverlay(group, overlay, streams, datasets, path="", log=None,
                 items=None, mode=STEP_ATTRIBUTES[0], root=None,
                 reported=None):
    """ adds overlay fields as soft links to an h5map group

    Existing items of the group are kept.

    :param group: h5map group
    :type group: :obj:`dict` or :class:`blissdata.h5map.Group`
    :param overlay: overlay group
    :type overlay: :obj:`dict` <:obj:`str`, `any`>
    :param streams: dataset paths by stream names
    :type streams: :obj:`dict` <:obj:`str`, :obj:`str`>
    :param datasets: paths of other datasets
    :type datasets: :obj:`list` <:obj:`str`>
    :param path: group path
    :type path: :obj:`str`
    :param log: logger
    :type log: :class:`logging.Logger`
    :param items: item factory, :class:`DictItems` if None
    :type items: :class:`DictItems` or :class:`ModelItems`
    :param mode: mode of attributes of STEP fields, i.e. ``target``:
                 attributes are added to the linked BLISS datasets,
                 ``dataset``: datasets of the profile with their attributes
                 instead of links, ``none``: no attributes
    :type mode: :obj:`str`
    :param root: h5map of the file root with absolute link targets,
                 *group* if None
    :type root: :obj:`dict` or :class:`blissdata.h5map.Group`
    :param reported: already reported attributes
    :type reported: :obj:`set` <:obj:`str`>
    :returns: number of added links and datasets
    :rtype: :obj:`int`
    """
    items = items or DictItems()
    root = group if root is None else root
    reported = reported if reported is not None else set()
    added = 0
    children = _get(group, "children")
    opts = dict(mode=mode, root=root, reported=reported)
    for name, item in overlay.get("children", {}).items():
        cpath = "%s/%s" % (path, name)
        if item.get("type") == "group":
            child = children.get(name)
            if child is None:
                child = items.group(item.get("attributes") or {})
                nadded = applyOverlay(
                    child, item, streams, datasets, cpath, log, items,
                    **opts)
                if nadded:
                    children[name] = child
                added += nadded
            elif itemType(child) == "group":
                nadded = applyOverlay(
                    child, item, streams, datasets, cpath, log, items,
                    **opts)
                added += nadded
                if nadded:
                    # attributes of the profile which BLISS does not set
                    attrs = _get(child, "attributes")
                    for aname, avalue in (
                            item.get("attributes") or {}).items():
                        if attrs is not None and aname not in attrs:
                            try:
                                attrs[aname] = items.attribute(avalue)
                            except Exception:
                                pass
            elif log:
                log.debug("nxsrecconfig: %s exists, skipped" % cpath)
        elif name not in children:
            target = targetPath(item["stream"], streams, datasets)
            if not target or target == cpath:
                continue
            attributes = {} if mode not in STEP_ATTRIBUTES[:2] \
                or item.get("link") else (item.get("attributes") or {})
            if mode == "dataset" and attributes:
                # a dataset of the BLISS stream with profile attributes
                stream = itemStream(findItem(root, target)[2])
                if stream:
                    children[name] = items.dataset(stream, attributes)
                    added += 1
                    continue
            children[name] = items.link(target)
            added += 1
            if attributes:
                addAttributes(root, target, attributes, log, items,
                              reported)
    return added


def addProfileLinks(mapping, overlay, log=None, items=None,
                    mode=STEP_ATTRIBUTES[0], reported=None):
    """ adds STEP fields of a profile to NXentry groups of an h5map

    :param mapping: h5map of a file root
    :type mapping: :obj:`dict` or :class:`blissdata.h5map.Group`
    :param overlay: overlay of the entry content
    :type overlay: :obj:`dict` <:obj:`str`, `any`>
    :param log: logger
    :type log: :class:`logging.Logger`
    :param items: item factory, :class:`DictItems` if None
    :type items: :class:`DictItems` or :class:`ModelItems`
    :param mode: mode of attributes of STEP fields, i.e. ``target``,
                 ``dataset`` or ``none``, see :func:`applyOverlay`
    :type mode: :obj:`str`
    :param reported: already reported attributes
    :type reported: :obj:`set` <:obj:`str`>
    :returns: number of added links and datasets
    :rtype: :obj:`int`
    """
    added = 0
    for name, child in (_get(mapping, "children") or {}).items():
        if itemType(child) != "group" or attributeValue(
                (_get(child, "attributes") or {}).get("NX_class")) \
                != "NXentry":
            continue
        entry = "/%s" % name
        streams, datasets = itemPaths(child, entry)
        added += applyOverlay(
            child, overlay, streams, datasets, entry, log, items,
            mode=mode, root=mapping, reported=reported)
    return added


def applyFields(mapping, fields, log=None, items=None, reported=None):
    """ keeps dtypes of profile fields in NXentry groups of an h5map

    BLISS stores scan metadata values as int64, float64, bool or str.
    Values of datasets and attributes of the profile, i.e. of INIT and
    FINAL fields, are replaced by their typed items if their values are
    the same.  Different values of the profile are reported, BLISS keeps
    its own items at the same paths.

    :param mapping: h5map of the scan file
    :type mapping: :obj:`dict` or :class:`blissdata.h5map.Group`
    :param fields: data items of the profile by paths relative to the
                   entry, attributes with ``<path>@<name>`` keys
    :type fields: :obj:`dict` <:obj:`str`, `any`>
    :param log: logger
    :type log: :class:`logging.Logger`
    :param items: item factory, :class:`DictItems` if None
    :type items: :class:`DictItems` or :class:`ModelItems`
    :param reported: paths of already reported fields
    :type reported: :obj:`set` <:obj:`str`>
    :returns: number of typed items
    :rtype: :obj:`int`
    """
    items = items or DictItems()
    reported = reported if reported is not None else set()
    typed = 0
    for ename, entry in (_get(mapping, "children") or {}).items():
        if itemType(entry) != "group" or attributeValue(
                (_get(entry, "attributes") or {}).get("NX_class")) \
                != "NXentry":
            continue
        for path, item in fields.items():
            fpath, _, aname = path.partition("@")
            parent, name, node = None, None, entry
            for nm in [nm for nm in fpath.split("/") if nm]:
                children = _get(node, "children") \
                    if itemType(node) == "group" else None
                if not children or nm not in children:
                    node = None
                    break
                parent, name, node = children, nm, children[nm]
            if node is None:
                continue
            tp = itemType(node)
            if aname:
                attrs = _get(node, "attributes") \
                    if tp in ("group", "dataset") else None
                if not attrs or aname not in attrs:
                    continue
                current = attrs[aname]
            elif tp != "dataset":
                continue
            elif _get(node, "type") == "dataset":
                current = _get(node, "value")
            else:
                current = node
            ours, theirs = dataArray(item), dataArray(current)
            if ours is None or theirs is None:
                continue
            if not sameValues(ours, theirs):
                key = "/%s/%s" % (ename, path)
                if log and key not in reported:
                    log.warning(
                        "nxsrecconfig: %s of the NeXus profile is not "
                        "written, BLISS provides it" % key)
                reported.add(key)
                continue
            if not typedItem(item):
                continue
            new = items.data(item)
            if aname:
                attrs[aname] = new
            elif _get(node, "type") == "dataset":
                if isinstance(node, dict):
                    node["value"] = new
                else:
                    node.value = new
            else:
                parent[name] = new
            typed += 1
    return typed


def addLogs(mapping, logs, log=None, items=None):
    """ adds configuration logs of a profile, e.g. its XML configuration,
    to ``nexus_logs/configuration`` groups of NXentry groups of an h5map

    Existing fields of BLISS are kept.

    :param mapping: h5map of the scan file
    :type mapping: :obj:`dict` or :class:`blissdata.h5map.Group`
    :param logs: string values and attributes of fields by their names
    :type logs: :obj:`dict` <:obj:`str`,
                (:obj:`str`, :obj:`dict` <:obj:`str`, `any`>)>
    :param log: logger
    :type log: :class:`logging.Logger`
    :param items: item factory, :class:`DictItems` if None
    :type items: :class:`DictItems` or :class:`ModelItems`
    :returns: number of added fields
    :rtype: :obj:`int`
    """
    items = items or DictItems()
    added = 0
    for ename, entry in (_get(mapping, "children") or {}).items():
        if itemType(entry) != "group" or attributeValue(
                (_get(entry, "attributes") or {}).get("NX_class")) \
                != "NXentry":
            continue
        group = entry
        for gname in [LOGS_GROUP, LOGS_CONFIGURATION]:
            children = _get(group, "children")
            if children is None:
                group = None
                break
            if gname not in children:
                children[gname] = items.group({"NX_class": "NXcollection"})
            elif itemType(children[gname]) != "group":
                if log:
                    log.warning(
                        "nxsrecconfig: /%s/%s is not a group, the logs of "
                        "the NeXus profile are not written" % (ename, gname))
                group = None
                break
            group = children[gname]
        if group is None:
            continue
        children = _get(group, "children")
        for name, (value, attributes) in logs.items():
            if name not in children:
                children[name] = items.string(value, attributes or {})
                added += 1
    return added


def scanKey(scan_info):
    """ provides the key of a scan

    :param scan_info: scan info
    :type scan_info: :obj:`dict` <:obj:`str`, `any`>
    :returns: file name and scan number
    :rtype: (:obj:`str`, :obj:`int`)
    """
    return (posixpath.normpath(str(scan_info.get("filename") or "")),
            scan_info.get("scan_nb"))


class NXSH5MapHook(object):

    """ hook of the BLISS h5map generation
    """

    def __init__(self, log=None):
        """ constructor

        :param log: logger
        :type log: :class:`logging.Logger`
        """
        #: (:class:`logging.Logger`) logger
        self.log = log or logging.getLogger("nxsrecconfig")
        #: (:obj:`dict` <:obj:`tuple`, :obj:`dict`>) overlays by scans
        self.overlays = {}
        #: (:obj:`dict` <:obj:`tuple`, :obj:`dict`>) profile fields by scans
        self.fields = {}
        #: (:obj:`dict` <:obj:`tuple`, :obj:`set`>) reported fields by scans
        self.reported = {}
        #: (:obj:`dict` <:obj:`tuple`, :obj:`str`>) modes of attributes of
        #:    STEP fields by scans
        self.modes = {}
        #: (:obj:`dict` <:obj:`tuple`, :obj:`dict`>) configuration logs
        #:    of the profile by scans
        self.logs = {}
        #: (callable) the original h5map generator
        self.original = None
        #: (:obj:`module`) module of the h5map generator
        self.module = None
        #: (:obj:`module`) module of the BLISS h5map hooks, i.e.
        #:     :mod:`bliss.scanning.h5map_hooks`
        self.registry = None

    def setOverlay(self, scan_info, overlay, mode=STEP_ATTRIBUTES[0]):
        """ sets the overlay of a scan

        :param scan_info: scan info
        :type scan_info: :obj:`dict` <:obj:`str`, `any`>
        :param overlay: overlay of the entry content or None
        :type overlay: :obj:`dict` <:obj:`str`, `any`>
        :param mode: mode of attributes of STEP fields, i.e. ``target``,
                     ``dataset`` or ``none``, see :func:`applyOverlay`
        :type mode: :obj:`str`
        """
        key = scanKey(scan_info)
        if overlay:
            self.overlays[key] = overlay
            self.modes[key] = mode
        else:
            self.overlays.pop(key, None)
            self.modes.pop(key, None)

    def setFields(self, scan_info, fields, update=False):
        """ sets values of INIT and FINAL fields of the profile of a scan

        :param scan_info: scan info
        :type scan_info: :obj:`dict` <:obj:`str`, `any`>
        :param fields: data items by paths relative to the entry,
                       see :func:`entryFields`
        :type fields: :obj:`dict` <:obj:`str`, `any`>
        :param update: add the fields to the fields of the scan,
                       e.g. FINAL fields at the end of the scan
        :type update: :obj:`bool`
        """
        key = scanKey(scan_info)
        if update and key in self.fields:
            self.fields[key].update(fields or {})
        elif fields:
            self.fields[key] = dict(fields)
            self.reported.pop(key, None)
        else:
            self.fields.pop(key, None)

    def setLogs(self, scan_info, logs):
        """ sets configuration logs of the profile of a scan,
        e.g. its XML configuration, see :func:`addLogs`

        :param scan_info: scan info
        :type scan_info: :obj:`dict` <:obj:`str`, `any`>
        :param logs: string values and attributes of fields by their names
        :type logs: :obj:`dict` <:obj:`str`,
                    (:obj:`str`, :obj:`dict` <:obj:`str`, `any`>)>
        """
        key = scanKey(scan_info)
        if logs:
            self.logs[key] = dict(logs)
        else:
            self.logs.pop(key, None)

    def clear(self, scan_info):
        """ removes overlay, fields and logs of a scan

        :param scan_info: scan info
        :type scan_info: :obj:`dict` <:obj:`str`, `any`>
        """
        key = scanKey(scan_info)
        self.overlays.pop(key, None)
        self.fields.pop(key, None)
        self.reported.pop(key, None)
        self.modes.pop(key, None)
        self.logs.pop(key, None)

    def apply(self, scan_info, mappings, end=None):
        """ adds profile links to the h5maps of a scan and keeps
        dtypes of the profile fields

        :param scan_info: scan info
        :type scan_info: :obj:`dict` <:obj:`str`, `any`>
        :param mappings: h5map models or dictionaries by file names,
                         updated in place
        :type mappings: :obj:`dict` <:obj:`str`, `any`>
        :param end: the last h5maps of the scan,
                    the scan info with ``end_reason`` if None
        :type end: :obj:`bool`
        :returns: updated mappings
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        key = scanKey(scan_info)
        overlay = self.overlays.get(key)
        fields = self.fields.get(key)
        mode = self.modes.get(key, STEP_ATTRIBUTES[0])
        logs = self.logs.get(key)
        reported = self.reported.setdefault(key, set())
        if end is None:
            end = "end_reason" in scan_info
        if end:
            # the last h5map of the scan
            self.clear(scan_info)
        if not overlay and not fields and not logs:
            return mappings
        for filename in list(mappings.keys()):
            if posixpath.normpath(str(filename)) != key[0]:
                continue
            mapping = mappings[filename]
            items = DictItems() if isinstance(mapping, dict) \
                else ModelItems()
            if fields:
                applyFields(mapping, fields, self.log, items, reported)
            if overlay:
                addProfileLinks(mapping, overlay, self.log, items, mode,
                                reported)
            if logs:
                addLogs(mapping, logs, self.log, items)
        return mappings

    def blissHook(self, scan, mappings, timing):
        """ adds profile links to the h5maps of a scan,
            called by :mod:`bliss.scanning.h5map_hooks`

        :param scan: BLISS scan
        :type scan: :class:`bliss.scanning.scan.Scan`
        :param mappings: h5maps by file names, updated in place
        :type mappings: :obj:`dict` <:obj:`str`,
                        :class:`blissdata.h5map.Group`>
        :param timing: ``META_TIMING.START`` or ``META_TIMING.END``
        :type timing: :class:`bliss.scanning.scan_meta.META_TIMING`
        :returns: updated mappings
        :rtype: :obj:`dict` <:obj:`str`, :class:`blissdata.h5map.Group`>
        """
        scan_info = scan.scan_info
        end = getattr(timing, "name", str(timing)) == "END"
        try:
            return self.apply(scan_info, mappings, end)
        except Exception as e:
            self.log.warning(
                "nxsrecconfig: profile links cannot be added: %s" % e)
            if end:
                self.clear(scan_info)
            return mappings

    def __call__(self, scan_info, *args, **kwargs):
        """ generates h5maps with profile links

        :param scan_info: scan info
        :type scan_info: :obj:`dict` <:obj:`str`, `any`>
        :returns: h5maps by file names
        :rtype: :obj:`dict` <:obj:`str`, `any`>
        """
        mappings = self.original(scan_info, *args, **kwargs)
        try:
            return self.apply(scan_info, mappings)
        except Exception as e:
            self.log.warning(
                "nxsrecconfig: profile links cannot be added: %s" % e)
            return mappings


def installHook(module=None, log=None, registry=None):
    """ installs the h5map hook in BLISS

    The hook is added to the BLISS h5map hooks if BLISS provides them,
    otherwise ``scan_info_to_h5map`` of the BLISS scan module is wrapped.

    :param module: module with ``scan_info_to_h5map`` to be wrapped,
                   :mod:`bliss.scanning.scan` if None
    :type module: :obj:`module`
    :param log: logger
    :type log: :class:`logging.Logger`
    :param registry: module with ``add_h5map_hook`` and
                     ``remove_h5map_hook``,
                     :mod:`bliss.scanning.h5map_hooks` if available
                     and *module* is None
    :type registry: :obj:`module`
    :returns: the installed hook
    :rtype: :class:`NXSH5MapHook`
    """
    if _HOOK:
        return _HOOK[0]
    hook = NXSH5MapHook(log)
    if registry is None and module is None:
        try:
            from bliss.scanning import h5map_hooks as registry
        except ImportError:
            registry = None
    if registry is not None:
        hook.registry = registry
        registry.add_h5map_hook(hook.blissHook)
    else:
        if module is None:
            import bliss.scanning.scan as module
        hook.module = module
        hook.original = module.scan_info_to_h5map
        module.scan_info_to_h5map = hook
    _HOOK.append(hook)
    return hook


def uninstallHook():
    """ removes the h5map hook from BLISS
    """
    while _HOOK:
        hook = _HOOK.pop()
        if hook.registry is not None:
            hook.registry.remove_h5map_hook(hook.blissHook)
        elif hook.module is not None and \
                hook.module.scan_info_to_h5map is hook:
            hook.module.scan_info_to_h5map = hook.original
