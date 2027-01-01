import os, tempfile, time, subprocess
from pathlib import Path
import bridge as b

with tempfile.TemporaryDirectory() as temp:
    b.RUNTIME = Path(temp)
    d = b.RUNTIME / "domovoy-schedule"
    d.mkdir()

    def start():
        p = subprocess.Popen(
            ["scheduler/target/release/domovoy-schedule", "--silent-test"],
            env=dict(os.environ, STATE_DIRECTORY=str(d), RUNTIME_DIRECTORY=str(d)),
        )
        for i in range(100):
            try:
                b.schedule()
                return p
            except OSError:
                time.sleep(0.04)
        p.terminate()
        raise RuntimeError("scheduler missing")

    p = start()
    try:
        for q in [
            "Домовой, таймер чай на пять минут",
            "пауза таймер чай",
            "продолжи таймер чай",
            "таймеры",
            "напомни через час полить цветы",
            "будильник на 7:30 по будням",
            "запусти секундомер",
            "секундомер пауза",
            "сбрось секундомер",
        ]:
            print(q, b.local(q))
        print(b.schedule())
        assert len(b.schedule()["items"]) == 3
        p.terminate()
        p.wait()
        p = start()
        assert len(b.schedule()["items"]) == 3
        for i in b.schedule()["items"]:
            b.schedule("remove", id=i["id"])
        assert not b.schedule()["items"]
        print(b.local("таймер на одну секунду"))
        for _ in range(35):
            if b.schedule()["ring"]:
                break
            time.sleep(0.1)
        assert b.schedule()["ring"]
        b.schedule("dismiss")
        assert not b.schedule()["ring"]
    finally:
        p.terminate()
        p.wait()
