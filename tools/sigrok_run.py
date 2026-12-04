"""Run a third-party sigrok protocol decoder (pysigrok-libsigrokdecode, GPL, installed with pip - not vendored) over
samples recorded from the chip's pads.  Used as an independent decoder of what the chip put on the wire."""
import functools

import sigrokdecode as srd
import importlib

from sigrokdecode import cond_matches
from sigrokdecode.output import Output


class MemInput:
    """Sample source holding one integer per sample (bit n = channel n); mirrors SrZipInput.wait()."""

    def __init__(self, samples, samplerate):
        self.data, self.samplerate = samples, samplerate
        self.callbacks = {}
        self.samplenum, self.matched, self.last_sample, self.start_samplenum = -1, None, None, None

    def add_callback(self, output_type, output_filter, fun):
        self.callbacks.setdefault(output_type, set()).add((output_filter, fun))

    def put(self, startsample, endsample, output_id, data):
        for _, cb in self.callbacks.get(output_id, ()):
            cb(startsample, endsample, data)

    def wait(self, conds=None):
        conds = [dict(c) for c in (conds or [])]
        if self.samplenum >= 0 and any(len(c) == 1 and c.get("skip", 1) <= 0 for c in conds):
            # libsigrokdecode: a skip of zero (or less) is satisfied by the current sample, no sample is consumed
            self.matched = [len(c) == 1 and c.get("skip", 1) <= 0 for c in conds]
            return tuple((self.data[self.samplenum] >> b) & 1 for b in range(32))
        self.matched = [False]
        while not any(self.matched):
            self.matched = [True] * (len(conds) if conds else 1)
            self.samplenum += 1
            if self.samplenum >= len(self.data):
                raise EOFError()
            sample = self.data[self.samplenum]
            if self.last_sample is None:
                self.last_sample, self.start_samplenum = sample, self.samplenum
            for i, cond in enumerate(conds):
                if "skip" in cond:
                    cond["skip"] -= 1
                    self.matched[i] = cond["skip"] == 0
                    continue
                self.matched[i] = cond_matches(cond, self.last_sample, sample)
            self.last_sample = sample
        return tuple((sample >> b) & 1 for b in range(32))


class _Collect(Output):
    def __init__(self, cls):
        self.cls, self.rows = cls, []

    def output(self, source, start, end, data):
        if type(source) is not self.cls:
            return
        ann = self.cls.annotations[data[0]][0]
        self.rows.append((start, end, ann, list(data[1])))


def decode(samples, decoder_id, pins, samplerate, options=None, stack=()):
    """pins: {sigrok channel id: bit number in the samples}.  `stack` = [(decoder id, options), ...] stacked on top
    (e.g. onewire_link -> onewire_network).  Returns the annotations of the top decoder as
    [(start, end, annotation class, [texts])]."""
    def load(did, opt):
        cls = importlib.import_module("decoders." + did).Decoder
        o = {x["id"]: x["default"] for x in getattr(cls, "options", ())}
        unknown = set(opt or {}) - set(o)
        assert not unknown, f"{did}: unknown sigrok option(s) {unknown}; valid: {sorted(o)}"
        o.update(opt or {})
        return cls, o
    cls, opts = load(decoder_id, options)
    chain = [{"cls": cls, "options": opts, "pin_mapping": pins}]
    for did, opt in stack:
        c2, o2 = load(did, opt)
        chain.append({"cls": c2, "options": o2, "pin_mapping": {}})
    inp = MemInput(samples, samplerate)
    out = _Collect(chain[-1]["cls"])
    srd.run_decoders(inp, out, chain, srd.OUTPUT_ANN, None)
    return out.rows
