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

""" NXSDataWriter configuration of a selector profile and scan

It creates the XML configuration of NXSDataWriter for a scan from the
profile of NXSRecSelector, i.e. the selected components, datasources,
user data and configuration variables, and from the scan channels.
It is used by the Sardana NeXus recorder and can be used by other scan
systems, e.g. BLISS.
"""

import json
import logging
import re

import numpy

try:
    import tango
except Exception:
    import PyTango as tango

from .TangoHosts import tangoHostError
from .Utils import DEFAULT_UNITS


class NumpyEncoder(json.JSONEncoder):

    """ JSON encoder of numpy values """

    def default(self, obj):
        """ converts numpy values to python values

        :param obj: object to convert
        :type obj: `any`
        :returns: converted object
        :rtype: `any`
        """
        if isinstance(obj, numpy.integer):
            return int(obj)
        elif isinstance(obj, numpy.floating):
            return float(obj)
        elif isinstance(obj, numpy.ndarray):
            return obj.tolist()
        elif isinstance(obj, numpy.bool_):
            return bool(obj)
        return json.JSONEncoder.default(self, obj)


def _item(elm, key):
    """ provides an item of a channel description

    :param elm: channel description, an object or a dictionary
    :type elm: `any`
    :param key: item name, e.g. ``name``, ``shape`` or ``dtype``
    :type key: :obj:`str`
    :returns: item value
    :rtype: `any`
    """
    if isinstance(elm, dict):
        return elm[key]
    return getattr(elm, key)


#: (:obj:`list` <:obj:`str`>) dtypes which cannot type frames of
#:    virtual datasets of value references
NON_VDS_DTYPES = ["str", "string", "bool", "encoded"]

#: (:obj:`list` <:obj:`str`>) dtypes of value references, i.e. of strings
STRING_DTYPES = ["str", "string"]

#: (:obj:`dict` <:class:`tango.CmdArgType`, :obj:`str`>)
#:    map of Tango:Numpy types
TANGO_DTYPES = {
    tango.DevLong64: "int64", tango.DevLong: "int32",
    tango.DevShort: "int16", tango.DevUChar: "uint8",
    tango.DevULong64: "uint64", tango.DevULong: "uint32",
    tango.DevUShort: "uint16", tango.DevDouble: "float64",
    tango.DevFloat: "float32", tango.DevString: "string",
    tango.DevBoolean: "bool", tango.DevEncoded: "encoded"}

#: (:obj:`str`) scheme of value references to HDF5 datasets
H5FILE_SCHEME = "h5file:"


def valueRefVDS(desc):
    """ checks if value references of a channel are stored as a virtual
    dataset, i.e. if the references are enabled, the value reference
    pattern refers to HDF5 files (``h5file://<file>::<dataset>``),
    the channel dtype is numeric and the frame shape is known

    :param desc: channel description with ``value_ref``,
                 ``value_ref_pattern``, ``dtype`` and ``shape``
    :type desc: :obj:`dict` <:obj:`str`, `any`>
    :returns: True if the channel is stored as a virtual dataset
    :rtype: :obj:`bool`
    """
    if not isinstance(desc, dict) or not desc.get("value_ref"):
        return False
    pattern = desc.get("value_ref_pattern") or ""
    if not str(pattern).strip().lower().startswith(H5FILE_SCHEME):
        return False
    if str(desc.get("dtype", "string")) in NON_VDS_DTYPES:
        return False
    shape = desc.get("shape") or []
    return len(shape) > 0 and all(int(sh) > 0 for sh in shape)


def valueRefFrames(pattern):
    """ checks if a value reference pattern refers to frames of
    multi-frame HDF5 datasets, i.e. if its dataset ends with a frame index,
    e.g. ``h5file://<file>::<dataset>[{index}]``

    :param pattern: value reference pattern
    :type pattern: :obj:`str`
    :returns: True if references contain frame indices
    :rtype: :obj:`bool`
    """
    pattern = str(pattern or "").strip()
    if not pattern.lower().startswith(H5FILE_SCHEME) or "::" not in pattern:
        return False
    dataset = pattern.split("::", 1)[1].strip()
    return dataset.endswith("]") and "[" in dataset


def channelValueDType(name):
    """ provides the dtype of the Value attribute of a channel, i.e. of
    its frames when the channel reports value references

    Only the attribute configuration is read, not the frame itself.

    :param name: channel device name, e.g. ``tango://<host>:<port>/<dev>``
    :type name: :obj:`str`
    :returns: numpy dtype name or None if it is not known
    :rtype: :obj:`str`
    """
    if tangoHostError(name):
        # see cppTango#1662
        return None
    try:
        cnf = tango.AttributeProxy("%s/Value" % name).get_config()
        return TANGO_DTYPES.get(cnf.data_type, None)
    except Exception:
        return None


def _optional_item(elm, key, default=None):
    """ provides an optional item of a channel description

    :param elm: channel description, an object or a dictionary
    :type elm: `any`
    :param key: item name, e.g. ``value_ref_enabled``
    :type key: :obj:`str`
    :param default: value of a missing item
    :type default: `any`
    :returns: item value
    :rtype: `any`
    """
    if isinstance(elm, dict):
        return elm.get(key, default)
    return getattr(elm, key, default)


def _to_bool(value):
    """ converts a flag, e.g. from a JSON or Tango string, to bool

    :param value: flag value
    :type value: `any`
    :returns: flag
    :rtype: :obj:`bool`
    """
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


class WriterConfiguration(object):

    """ NXSDataWriter configuration of a selector profile and scan """

    #: (:obj:`str`) name of a dynamic component which is not created,
    #:     i.e. not found by removeDynamicComponent of older recorders
    NO_DYNAMIC_COMPONENT = "__dynamic_component__unused__"

    def __init__(self, selector, conf=None, variables=None, log=None,
                 getalias=None, moveables=None, oddmntgrp=False,
                 cacheprefix="__configuration_",
                 dynamiccp="__dynamic_component__", valuerefvds=True):
        """ constructor

        :param selector: NXSRecSelector device proxy or
                         :class:`nxsrecconfig.Settings.Settings`
        :type selector: :class:`tango.DeviceProxy` or `any`
        :param conf: profile configuration of the selector
        :type conf: :obj:`dict` <:obj:`str`, `any`>
        :param variables: configuration variables, extended by the created
                          configuration, e.g. ``nexus_components``
        :type variables: :obj:`dict` <:obj:`str`, `any`>
        :param log: logger with debug, info and warning methods
        :type log: :class:`logging.Logger` or `any`
        :param getalias: provides an alias of a channel or None,
                         tango aliases by default
        :type getalias: callable
        :param moveables: provides moveable names of the scan system,
                          used for cache components
        :type moveables: callable
        :param oddmntgrp: measurement group not defined by the selector,
                          i.e. profile variables are not used
        :type oddmntgrp: :obj:`bool`
        :param cacheprefix: prefix of cache components
        :type cacheprefix: :obj:`str`
        :param dynamiccp: initial dynamic component name
        :type dynamiccp: :obj:`str`
        :param valuerefvds: store value references of channels to HDF5
                            frames as virtual datasets of the frames.
                            Otherwise, e.g. for scans published in
                            blissdata streams, the channels are fields
                            of the frames and their writer creates
                            the virtual datasets.
        :type valuerefvds: :obj:`bool`
        """
        #: (:class:`tango.DeviceProxy` or `any`) selector
        self.selector = selector
        #: (:obj:`dict` <:obj:`str`, `any`>) profile configuration
        self.conf = conf if conf is not None else {}
        #: (:obj:`dict` <:obj:`str`, `any`>) configuration variables
        self.variables = variables if variables is not None else {}
        #: (:class:`logging.Logger` or `any`) logger
        self.log = log or logging.getLogger("nxsrecconfig")
        #: (callable) alias provider
        self.getalias = getalias or self.tangoAlias
        #: (callable) moveable name provider
        self.moveables = moveables
        #: (:obj:`bool`) measurement group not defined by the selector
        self.oddmntgrp = oddmntgrp
        #: (:obj:`str`) prefix of cache components
        self.cacheprefix = cacheprefix
        #: (:obj:`str`) dynamic component name
        self.dynamicCP = dynamiccp
        #: (:obj:`bool`) the dynamic component was created
        self.dynamicCreated = False
        #: (:obj:`bool`) store value references of channels to HDF5
        #:     frames as virtual datasets
        self.valuerefvds = valuerefvds
        #: (:obj:`dict` <:obj:`str`, :obj:`str`>) device aliases
        self.deviceAliases = {}
        #: (:obj:`dict` <:obj:`str`, `None`>) dynamic datasources
        self.dynamicDataSources = {}
        #: (:obj:`list` <:obj:`str`>) moveable datasources
        self.moveableDataSources = []
        #: (:obj:`list` <:obj:`str`>) optional components
        self.availableComps = []
        #: (:obj:`list` <:obj:`str`>) ordered channel aliases
        self.aliases = []
        #: (:class:`tango.Database`) tango database
        self.__db = None
        #: (:obj:`bool`) ValueRefVDS of the selector, None if not read yet
        self.__selectorValueRefVDS = None

    def tangoAlias(self, name):
        """ provides a tango alias of a device name

        :param name: device name
        :type name: :obj:`str`
        :returns: alias or None
        :rtype: :obj:`str`
        """
        if name.startswith("tango://"):
            name = name[8:]
        if name.find('/') == -1:
            return name
        if name.find(':') >= 0:
            lst = name.split("/")
            name = "/".join(lst[1:])
        try:
            if self.__db is None:
                self.__db = tango.Database()
            alias = self.__db.get_alias(name)
        except Exception:
            alias = None
        return alias

    @classmethod
    def shortName(cls, name):
        """ provides a device name without the tango host

        :param name: device name
        :type name: :obj:`str`
        :returns: short device name
        :rtype: :obj:`str`
        """
        if name.startswith("tango://"):
            name = name[8:]
        if name.find('/') == -1:
            return name
        if name.find(':') >= 0:
            lst = name.split("/")
            name = "/".join(lst[1:])
        return name

    def command(self, command, *args):
        """ executes a selector command

        :param command: command name
        :type command: :obj:`str`
        :param args: command arguments
        :type args: :obj:`list` <`any`>
        :returns: command result
        :rtype: `any`
        """
        server = self.selector
        if server and command:
            if hasattr(server, 'command_inout'):
                if args:
                    return server.command_inout(command, args[0])
                else:
                    return server.command_inout(command)
            else:
                res = getattr(server, command)
                return res(*args)
        else:
            self.log.warning("%s.%s cannot be found" % (server, command))

    def confVar(self, var, default, decode=False, pass_default=False):
        """ provides a variable of the profile configuration

        :param var: variable name
        :type var: :obj:`str`
        :param default: default value
        :type default: `any`
        :param decode: True if the variable is a JSON string
        :type decode: :obj:`bool`
        :param pass_default: if True it returns the default value
        :type pass_default: :obj:`bool`
        :returns: variable value
        :rtype: `any`
        """
        if pass_default:
            return default
        if var in self.conf.keys():
            res = self.conf[var]
            if decode:
                try:
                    dec = json.loads(res)
                    return dec
                except Exception:
                    self.log.warning(
                        "%s = '%s' cannot be decoded" % (var, res))
                    return default
            else:
                return res
        else:
            self.log.warning("%s cannot be found" % (var))
            return default

    def serverVar(self, attr, default, decode=False, pass_default=False):
        """ provides a selector variable

        :param attr: variable name
        :type attr: :obj:`str`
        :param default: default value
        :type default: `any`
        :param decode: True if the variable is a JSON string
        :type decode: :obj:`bool`
        :param pass_default: if True it returns the default value
        :type pass_default: :obj:`bool`
        :returns: variable value
        :rtype: `any`
        """
        if pass_default:
            return default
        if self.selector and attr:
            res = getattr(self.selector, attr)
            if decode:
                try:
                    dec = json.loads(res)
                    return dec
                except Exception:
                    self.log.warning(
                        "%s = '%s' cannot be decoded" % (attr, res))
                    return default
            else:
                return res
        else:
            self.log.warning("%s cannot be found" % (attr))
            return default

    def collectAliases(self, envRec):
        """ collects aliases of the scan channels

        :param envRec: scan environment with ``counters``,
                       ``ref_moveables``, ``column_desc`` or ``datadesc``
        :type envRec: :obj:`dict` <:obj:`str`, `any`>
        """
        names = []
        if 'counters' in envRec:
            names.extend(str(elm) for elm in envRec['counters'])
        if 'ref_moveables' in envRec:
            names.extend(str(elm) for elm in envRec['ref_moveables'])
        if 'column_desc' in envRec:
            names.extend(str(elm['name']) for elm in envRec['column_desc']
                         if 'name' in elm.keys())
        if 'datadesc' in envRec:
            names.extend(str(_item(elm, "name"))
                         for elm in envRec['datadesc'])
        for name in names:
            alias = self.getalias(name)
            if alias:
                self.deviceAliases[alias] = name
            else:
                self.dynamicDataSources[name] = None

    def createDynamicComponent(self, envRec, dss, keys, udata,
                               nexuscomponents):
        """ creates a dynamic component

        :param envRec: scan environment with ``datadesc``
        :type envRec: :obj:`dict` <:obj:`str`, `any`>
        :param dss: datasource names
        :type dss: :obj:`list` <:obj:`str`>
        :param keys: INIT datasource names
        :type keys: :obj:`list` <:obj:`str`>
        :param udata: user data
        :type udata: :obj:`dict` <:obj:`str`, `any`>
        :param nexuscomponents: component names
        :type nexuscomponents: :obj:`list` <:obj:`str`>
        :returns: dynamic component name
        :rtype: :obj:`str`
        """
        self.log.debug('createDynamicComponent:  Step DSs: %s' % dss)
        self.log.debug('createDynamicComponent:  Init DSs: %s' % keys)
        self.log.debug('createDynamicComponent:  Init User Data: %s' % udata)
        lddict = []
        tdss = [ds for ds in dss if not ds.startswith("tango://")
                and ds not in nexuscomponents]
        tgdss = [self.shortName(ds) for ds in dss
                 if ds.startswith("tango://") and ds not in nexuscomponents]
        for dd in envRec.get('datadesc', []):
            alias = self.getalias(str(_item(dd, "name")))
            if alias in tdss and alias not in nexuscomponents:
                mdd = {}
                mdd["name"] = _item(dd, "name")
                mdd["shape"] = _item(dd, "shape")
                mdd["dtype"] = _item(dd, "dtype")
                mdd["strategy"] = 'STEP'
                # units of the channel, i.e. data_units of the measurement
                # group, by default units of the channel attribute
                units = _optional_item(dd, "data_units")
                if units not in DEFAULT_UNITS:
                    mdd["unit"] = str(units)
                self.__addValueRef(mdd, dd, alias)
                lddict.append(mdd)
        fields = {}
        for ky, vl in udata.items():
            if "@" not in ky:
                mdd = {}
                mdd["name"] = ky
                mdd["shape"] = numpy.shape(vl)
                try:
                    if mdd["shape"]:
                        rank = len(mdd["shape"])
                        for _ in range(rank):
                            vl = vl[0]
                    mdd["dtype"] = str(type(vl).__name__)
                except Exception as e:
                    self.log.warning(
                        "Cannot find a type of user data %s %s"
                        % (ky, str(e)))
                    mdd["dtype"] = 'string'
                mdd["strategy"] = 'INIT'
                fields[ky] = mdd
        for ky, vl in udata.items():
            if "@" in ky:
                fld, att = ky.split("@")[:2]
                if fld and att:
                    if fld in fields.keys():
                        fields[fld][att] = vl
        for mdd in fields.values():
            lddict.append(mdd)
        tdss.extend(tgdss)
        jddict = json.dumps(lddict, cls=NumpyEncoder)
        jdss = json.dumps(tdss, cls=NumpyEncoder)
        jkeys = json.dumps(keys, cls=NumpyEncoder)
        self.log.debug(
            'createDynamicComponent:  tango STEP datasources: %s' % tdss)
        self.log.debug(
            'createDynamicComponent:  channel STEP datasources: %s' % jddict)
        self.log.debug(
            'createDynamicComponent:  INIT datasources: %s' % jkeys)
        if not tdss and not lddict and not keys and nexuscomponents:
            # an empty dynamic component adds nothing to the configuration,
            # so it is neither stored in the configuration server nor removed.
            # It is kept without other components, i.e. the component list
            # of createWriterConfiguration must not be empty
            self.log.debug('createDynamicComponent:  nothing to add')
            self.dynamicCP = self.NO_DYNAMIC_COMPONENT
            self.dynamicCreated = False
            return None
        # the component may be stored even if the command fails, e.g. after
        # a timeout, and removing a missing component does nothing
        self.dynamicCreated = True
        self.dynamicCP = self.command(
            "createDynamicComponent", [jdss, jddict, jkeys])
        return self.dynamicCP

    def __channelProperties(self):
        """ provides channel properties of the profile

        :returns: channel properties, e.g. ``value_ref_enabled``
                  and ``value_ref_pattern`` by channel aliases
        :rtype: :obj:`dict` <:obj:`str`, :obj:`dict`>
        """
        props = self.conf.get("ChannelProperties", None)
        if isinstance(props, str):
            try:
                props = json.loads(props)
            except Exception:
                self.log.warning(
                    "ChannelProperties = '%s' cannot be decoded" % props)
                props = None
        return props if isinstance(props, dict) else {}

    def __addValueRef(self, mdd, desc, alias):
        """ adds value reference settings of a channel to its description
        for the dynamic component, i.e. ``value_ref`` and
        ``value_ref_pattern``

        The settings of the scan channel description take precedence
        over the channel properties of the profile.

        :param mdd: channel description of the dynamic component
        :type mdd: :obj:`dict` <:obj:`str`, `any`>
        :param desc: channel description of the scan
        :type desc: `any`
        :param alias: channel alias
        :type alias: :obj:`str`
        """
        enabled = _optional_item(desc, "value_ref_enabled")
        pattern = _optional_item(desc, "value_ref_pattern")
        if enabled is None or pattern is None:
            props = self.__channelProperties()
            if enabled is None:
                enabled = (props.get("value_ref_enabled") or {}).get(alias)
            if pattern is None:
                pattern = (props.get("value_ref_pattern") or {}).get(alias)
        if not _to_bool(enabled):
            return
        mdd["value_ref"] = True
        mdd["value_ref_pattern"] = str(pattern or "")
        asvds = self.__valueRefVDS(alias)
        if asvds and str(mdd.get("dtype")) in STRING_DTYPES:
            # sardana reports the dtype of the ValueRef attribute,
            # i.e. a string, if the measurement group does not store
            # the dtype of the channel
            mdd["dtype"] = self.__frameDType(mdd)
        if asvds and valueRefVDS(mdd):
            if not self.valuerefvds:
                # a field of frames, e.g. a blissdata stream of
                # references, which its writer stores as a virtual dataset
                mdd.pop("value_ref")
                mdd.pop("value_ref_pattern")
        else:
            if not asvds:
                self.log.info(
                    "createDynamicComponent: value references of %s are "
                    "stored as strings, i.e. ValueRefVDS is off" % alias)
            else:
                self.log.info(
                    "createDynamicComponent: value references of %s are "
                    "stored as strings, i.e. not as a virtual dataset of "
                    "HDF5 frames (pattern: '%s', dtype: %s, shape: %s)"
                    % (alias, mdd["value_ref_pattern"], mdd.get("dtype"),
                       mdd.get("shape")))
            # one reference string per scan point instead of a frame
            mdd["shape"] = []
            mdd["dtype"] = "string"
            mdd.pop("unit", None)

    def __valueRefVDS(self, alias):
        """ checks if value references of a channel to HDF5 datasets
        are stored as a virtual dataset, i.e. the ``value_ref_vds``
        channel property or ValueRefVDS of the selector by default

        :param alias: channel alias
        :type alias: :obj:`str`
        :returns: True if references are stored as a virtual dataset
        :rtype: :obj:`bool`
        """
        props = self.__channelProperties()
        value = (props.get("value_ref_vds") or {}).get(alias)
        if value is not None:
            return _to_bool(value)
        if self.__selectorValueRefVDS is None:
            self.__selectorValueRefVDS = True
            try:
                if hasattr(self.selector, "read_attribute"):
                    value = self.selector.read_attribute(
                        "ValueRefVDS").value
                else:
                    value = getattr(self.selector, "valueRefVDS", True)
                if value is not None:
                    self.__selectorValueRefVDS = _to_bool(value)
            except Exception as e:
                # selectors without ValueRefVDS
                self.log.debug(
                    "createDynamicComponent: ValueRefVDS of the selector "
                    "cannot be read: %s" % str(e))
        return self.__selectorValueRefVDS

    def __frameDType(self, mdd):
        """ provides the dtype of frames referenced by channel values
        from the Value attribute of the channel, if the references
        could be stored as a virtual dataset

        :param mdd: channel description of the dynamic component
        :type mdd: :obj:`dict` <:obj:`str`, `any`>
        :returns: numpy dtype name of frames or the channel dtype
        :rtype: :obj:`str`
        """
        dtype = mdd.get("dtype")
        vds = dict(mdd)
        vds["dtype"] = "float64"
        if not valueRefVDS(vds):
            return dtype
        fdtype = channelValueDType(str(mdd["name"]))
        if fdtype and fdtype not in NON_VDS_DTYPES:
            self.log.debug(
                "createDynamicComponent: frames of %s are of %s "
                "(from its Value attribute)" % (mdd["name"], fdtype))
            return fdtype
        return dtype

    def removeDynamicComponent(self):
        """ removes the dynamic component if it was created
        """
        if not self.dynamicCreated:
            return
        self.command("removeDynamicComponent", str(self.dynamicCP))

    def availableComponents(self):
        """ provides available components

        :returns: available component names
        :rtype: :obj:`list` <:obj:`str`>
        """
        cmps = self.command("availableComponents")
        if self.availableComps:
            return list(set(cmps) & set(self.availableComps))
        else:
            return cmps

    def __moveableNames(self):
        """ provides moveable names of the scan system

        :returns: moveable names
        :rtype: :obj:`list` <:obj:`str`>
        """
        if self.moveables is None:
            return []
        return list(self.moveables())

    def __componentSources(self, cmps):
        """ provides datasources of all components with one selector call

        :param cmps: component names
        :type cmps: :obj:`list` <:obj:`str`>
        :returns: datasource descriptions by component name or None
                  if they cannot be fetched at once, e.g. for a wrongly
                  defined component or an older selector
        :rtype: :obj:`dict` <:obj:`str`, :obj:`list` <:obj:`dict`>>
        """
        if not cmps:
            return {}
        try:
            cpdss = json.loads(
                self.command("componentSources", list(cmps)))
            sources = dict((cp, []) for cp in cmps)
            for ds in cpdss:
                cp = ds.get("cpname")
                if cp not in sources:
                    return None
                sources[cp].append(ds)
            return sources
        except Exception as e:
            self.log.debug(
                "searchDataSources:  datasources of all components "
                "cannot be fetched at once: %s" % str(e))
            return None

    def searchDataSources(self, nexuscomponents, cfm, dyncp, userkeys):
        """ searches the datasources of the scan in the components

        :param nexuscomponents: component names
        :type nexuscomponents: :obj:`list` <:obj:`str`>
        :param cfm: components from measurement group flag
        :type cfm: :obj:`bool`
        :param dyncp: dynamic components flag
        :type dyncp: :obj:`bool`
        :param userkeys: user data keys
        :type userkeys: :obj:`list` <:obj:`str`>
        :returns: selected datasources, datasources not found,
                  components required by datasources,
                  missing user data keys and cache datasources
        :rtype: :obj:`tuple` <:obj:`list` <:obj:`str`>,
                :obj:`list` <:obj:`str`>,
                :obj:`dict` <:obj:`str`, :obj:`list` <:obj:`str`>>,
                :obj:`list` <:obj:`str`>, :obj:`list` <:obj:`str`>>
        """
        self.log.debug('searchDataSources: Init: %s' % str(
            [nexuscomponents, cfm, dyncp, userkeys]))
        dsFound = {}
        dsNotFound = []
        allcpdss = []
        cachedss = []
        cpReq = {}
        keyFound = set()
        if cfm:
            cmps = list(set(nexuscomponents) |
                        set(self.availableComponents()))
        else:
            cmps = list(set(nexuscomponents) &
                        set(self.availableComponents()))
        if self.oddmntgrp:
            nds = []
        else:
            nds = self.command("selectedDataSources")
        nds = nds if nds else []
        datasources = list(set(nds) | set(self.deviceAliases.keys()))
        hascpsrcs = hasattr(self.selector, 'componentSources')
        cpsources = self.__componentSources(cmps) if hascpsrcs else None
        for cp in cmps:
            self.log.debug('searchDataSources:  component item: %s' % cp)
            try:
                if hascpsrcs:
                    if cpsources is not None:
                        cpdss = cpsources.get(cp, [])
                    else:
                        cpdss = json.loads(
                            self.command("componentSources", [cp]))
                    adss = [ds["dsname"] for ds in cpdss
                            if 'parentobj' not in ds or
                            ds['parentobj'] in ['field', 'map', 'vds']]
                    allcpdss.extend(adss)
                    if cp.startswith(self.cacheprefix):
                        cachedss.extend(adss)
                        cldss = [ds["dsname"] for ds in cpdss
                                 if ('parentobj' not in ds or
                                     ds['parentobj'] in
                                     ['field', 'map', 'vds'])
                                 and ds["dstype"] == 'CLIENT']
                        self.moveableDataSources.extend(
                            list(set(cldss) & set(self.__moveableNames())))
                else:
                    cpdss = json.loads(
                        self.command("componentClientSources", [cp]))
                dss = [ds["dsname"] for ds in cpdss
                       if ds["strategy"] == 'STEP' and
                       ds["dstype"] == 'CLIENT']
                reckeys = [ds["record"] for ds in cpdss
                           if ds["dstype"] == 'CLIENT']
                keyFound.update(set(reckeys))
            except Exception as e:
                if cp in nexuscomponents:
                    self.log.warning(
                        "Component '%s' wrongly defined in DB!" % cp)
                    self.log.warning("Error: '%s'" % str(e))
                else:
                    self.log.debug(
                        "searchDataSources:  Component '%s' wrongly "
                        "defined in DB!" % cp)
                    self.log.debug("Error: '%s'" % str(e))
                dss = []
            if dss:
                cdss = list(set(dss) & set(datasources))
                for ds in cdss:
                    self.log.debug(
                        "searchDataSources:  '%s' found in '%s'"
                        % (ds, cp))
                    if ds not in dsFound.keys():
                        dsFound[ds] = []
                    dsFound[ds].append(cp)
                    if cp not in cpReq.keys():
                        cpReq[cp] = []
                    cpReq[cp].append(ds)
        missingKeys = set(userkeys) - keyFound
        datasources.extend(self.dynamicDataSources.keys())
        for ds in datasources:
            if ds not in dsFound.keys() and ds not in allcpdss:
                dsNotFound.append(ds)
                if not dyncp:
                    self.log.warning(
                        "Warning: '%s' will not be stored. "
                        "It was not found in Components!"
                        " Consider setting: NeXusDynamicComponents=True"
                        % ds)
            elif not cfm and ds not in allcpdss:
                if not set(dsFound[ds]) & set(nexuscomponents):
                    dsNotFound.append(ds)
                    if not dyncp:
                        self.log.warning(
                            "Warning: '%s' will not be stored. "
                            "It was not found in User Components!"
                            " Consider setting: "
                            "NeXusDynamicComponents=True" % ds)
        return (nds, dsNotFound, cpReq, list(missingKeys), cachedss)

    def create(self, envRec, userdata):
        """ creates the NXSDataWriter configuration

        The created dynamic component has to be removed with
        :meth:`removeDynamicComponent` when the scan ends.

        :param envRec: scan environment with ``datadesc``, and
                       ``ref_moveables``, ``counters`` or ``column_desc``
        :type envRec: :obj:`dict` <:obj:`str`, `any`>
        :param userdata: user data, extended by sanitized missing keys
        :type userdata: :obj:`dict` <:obj:`str`, `any`>
        :returns: XML configuration
        :rtype: :obj:`str`
        """
        odd = self.oddmntgrp
        cfm = self.confVar("ComponentsFromMntGrp", False, pass_default=odd)
        dyncp = self.confVar("DynamicComponents", True, pass_default=odd)
        self.collectAliases(envRec)
        mandatory = self.command("mandatoryComponents")
        self.log.info("Default Components %s" % str(mandatory))
        nexuscomponents = []
        lst = self.serverVar('components', None, False, pass_default=odd)
        if isinstance(lst, (tuple, list)):
            nexuscomponents.extend(lst)
        self.log.info("User Components %s" % str(nexuscomponents))
        allnexuscomponents = list(set(nexuscomponents) | set(mandatory))
        ccomp = None
        if hasattr(self.selector, "cachecomponent"):
            ccomp = self.selector.cachecomponent
        if ccomp:
            self.log.info("Cache Component %s" % str(ccomp))
            nexuscomponents = [ccomp]
            allnexuscomponents = [ccomp]
        self.availableComps = []
        lst = self.confVar("OptionalComponents", None, True,
                           pass_default=odd)
        if isinstance(lst, (tuple, list)):
            self.availableComps.extend(lst)
        self.availableComps = list(set(self.availableComps))
        self.log.info("Available Components %s" % str(
            self.availableComponents()))
        nds, dsNotFound, cpReq, missingKeys, cachedss = \
            self.searchDataSources(
                allnexuscomponents, cfm, dyncp, userdata.keys())
        self.log.debug("create:  DataSources Not Found : %s" % dsNotFound)
        self.log.debug("create:  Components required : %s" % cpReq)
        self.log.debug("create:  Missing User Data : %s" % missingKeys)
        if "InitDataSources" in self.conf.keys():
            ids = self.confVar("InitDataSources", None, True,
                               pass_default=odd)
        else:
            idsdct = self.confVar("DataSourcePreselection", None, True,
                                  pass_default=odd)
            ids = [k for (k, vl) in idsdct.items() if vl] \
                if idsdct else None
        self.variables["nexus_init_datasources"] = \
            " ".join(missingKeys + list(ids or []))
        udata = {str(re.sub(r"[^0-9a-zA-Z@_]+", "_", str(ky))): userdata[ky]
                 for ky in missingKeys}
        if userdata:
            userdata.update(udata)
        ids = list((set(ids or []) - set(cachedss)) |
                   set(self.moveableDataSources))
        if self.createDynamicComponent(
                envRec, dsNotFound if dyncp else [], ids, udata,
                nexuscomponents):
            nexuscomponents.append(str(self.dynamicCP))
        if cfm:
            self.log.info("Sardana Components %s" % cpReq.keys())
            nexuscomponents.extend(cpReq.keys())
        nexuscomponents = list(set(nexuscomponents))
        nexusvariables = {}
        dct = self.confVar("ConfigVariables", None, True)
        if isinstance(dct, dict):
            nexusvariables = dct
        oldtoswitch = None
        try:
            self.log.info("Components %s" % list(
                set(nexuscomponents) | set(mandatory)))
            toswitch = set()
            for dd in envRec.get('datadesc', []):
                alias = self.getalias(str(_item(dd, "name")))
                if alias:
                    toswitch.add(alias)
            toswitch.update(set(nds))
            och = self.confVar("OrderedChannels", None, True,
                               pass_default=odd)
            allcp = list(nexuscomponents)
            allcp.extend(list(toswitch))
            och = och or []
            self.aliases = [ch for ch in och if ch in allcp]
            if self.aliases:
                self.variables["mgchannels"] = " ".join(self.aliases)
            timers = self.command("availableTimers")
            if timers:
                self.variables["timers"] = " ".join(timers)
            self.variables["nexus_components"] = " ".join(nexuscomponents)
            moveables = [str(ds) for ds in envRec.get('ref_moveables', [])]
            stepdss = [ds for ds in moveables if ds in toswitch]
            stepdss.extend([str(ds) for ds in toswitch
                            if ds not in moveables])
            self.variables["nexus_step_datasources"] = " ".join(stepdss)
            self.selector.configVariables = json.dumps(
                dict(nexusvariables, **self.variables), cls=NumpyEncoder)
            self.log.debug("VAR %s" % self.selector.configVariables)
            self.command("updateConfigVariables")
            self.log.debug("create:  Aliases: %s" % str(self.aliases))
            self.log.debug("create:  Switching to STEP mode: %s" % stepdss)
            oldtoswitch = self.serverVar('stepdatasources', '[]', False)
            stepdss = str(json.dumps(list(toswitch)))
            self.selector.stepdatasources = stepdss
            if hasattr(self.selector, 'linkdatasources'):
                self.selector.linkdatasources = stepdss
            cnfxml = self.command(
                "createWriterConfiguration", nexuscomponents)
        finally:
            self.selector.configVariables = json.dumps(nexusvariables)
            if oldtoswitch is not None:
                self.selector.stepdatasources = oldtoswitch
        return cnfxml
