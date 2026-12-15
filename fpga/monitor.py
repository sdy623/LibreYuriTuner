"""Lift the accepted Air symbol nets in a disposable copy of generated radio.v."""
def edit(path, pairs):
    text = path.read_text(encoding="utf8")
    for old, new in pairs:
        if text.count(old) != 1:
            raise ValueError(f"wrong B2c input {path}: {old!r}")
        text = text.replace(old, new)
    path.write_bytes(text.encode("utf8"))


def lift(radio):
    src = radio.read_text(encoding="utf8").split("module \\radio.receiver (")[1].split("endmodule")[0]
    for port, net, count in [("frame5",14,1), ("position5",60,1), (r"\port$3970$0 ",75,2),
                             (r"\port$3974$0 ",77,2), (r"\port$3962$0 ",57,2),
                             (r"\port$11393$0 ",73,2), (r"\port$11379$0 ",71,2)]:
        if src.count(f".{port}(\\$signal${net} )") != count:
            raise ValueError(f"changed net {port}")
    header = "module \\radio.receiver (" + src.split(");",1)[0] + ");"
    edit(radio, [
        ("module radio(adc_i,", "module radio(monitor, adc_i,"),
        ("rx_peak, adc_iv);", "rx_peak, adc_iv);\n  output [44:0] monitor;"),
        (r"\radio.receiver  receiver (", r"\radio.receiver  receiver (.monitor(monitor),"),
        (header, header.replace("(rst,", "(monitor, rst,") + r"""
  output [44:0] monitor;
  // Air: abort, mv & take, frame, position, corrected Q/I.
  assign monitor = {\$signal$71 , \$signal$57 & \$signal$73 ,
                    \$signal$14 , \$signal$60 , \$signal$77 , \$signal$75 };""")
    ])
