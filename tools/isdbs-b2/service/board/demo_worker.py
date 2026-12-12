"""Synthetic, non-RF Receiver Service backend. No broadcast files required."""
from pathlib import Path
import sys
here=Path(__file__).resolve().parent
sys.path[:0]=[str(here),str(here.parent)]
from mock_worker import Replay, main
from yurituner import training


class Demo(Replay):
    ids = tuple(training._MUX)
    packets = 128*80

    def __init__(self, emit):
        super().__init__(emit)
        for tid in self.ids:
            sid=training._MUX[tid][0][0]
            row=dict(tsid=tid,sid=sid,if_hz=training.IF_HZ)
            self.files[tid]=b"".join(training.batches(row,self.packets))

    def tune(self,hz,tsid):
        actual=super().tune(hz,tsid)
        self.locked=hz==training.IF_HZ
        return actual


if __name__=="__main__":
    if sys.argv[1:]:
        raise SystemExit("demo_worker is mock only")
    sys.exit(main(Demo))
