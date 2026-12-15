import unittest
import struct
import worker

class SymbolTests(unittest.TestCase):
    def test_sliced_read_and_invalidation(self):
        class Registers:
            def __init__(self):
                self._mmio = self
                self.values = {0x300:0x53594d31, 0x314:17, 0x60:17, 0x14:3}

            def write(self, address, value):
                if address == 0x304:
                    self.values[address] = 2 if value == 1 else 0
                else:
                    self.assert_index(address, value)

            def assert_index(self, address, value):
                assert address == 0x308 and 0 <= value < 1024
                self.values.update({0x30c:0x1000+value, 0x310:543+value})

            def _read(self, address):
                return self.values[address]

        rx = Registers()
        bank = worker.SymbolBank(rx)
        bank.arm(17)
        for n in range(15):
            self.assertIsNone(bank.step())
            self.assertEqual(len(bank.words), (n+1)*64)
        self.assertEqual(struct.unpack("<1027I",bank.step()), (17,543,1566,*range(4096,5120)))
        self.assertIsNone(bank.step())
        for key, wrong in ((0x314,18),(0x60,18),(0x14,1),(0x304,0)):
            bank.arm(17)
            for _ in range(15):
                self.assertIsNone(bank.step())
            old = rx.values[key]
            rx.values[key] = wrong
            self.assertIsNone(bank.step())
            self.assertIsNone(bank.words)
            rx.values[key] = old
        rx.values[0x300]=0
        with self.assertRaises(RuntimeError):
            worker.SymbolBank(rx)

if __name__=="__main__":
    unittest.main()
