"""Generate the short notification chime used by the scheduler."""

import math
import struct
import wave

with wave.open("signal.wav", "wb") as stream:
    stream.setparams((1, 2, 22050, 0, "NONE", ""))
    for pitch in (660, 880, 660, 880):
        stream.writeframes(
            b"".join(
                struct.pack(
                    "<h",
                    int(
                        13000
                        * math.sin(2 * math.pi * i * pitch / 22050)
                        * math.sin(math.pi * i / 9000) ** 2
                    ),
                )
                for i in range(9000)
            )
        )
