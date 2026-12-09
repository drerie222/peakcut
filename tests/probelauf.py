"""Lokaler Probelauf des synthetischen Livestreams.

    python tests/probelauf.py

Gleicher Weg wie tests/test_live_pipeline.py: ffmpeg erzeugt Bild, Facecam und
Ton auf dieser Maschine, die echte Pipeline erkennt zwei getrennte Momente,
rendert sie und legt Buffer-Entwürfe sowie Discord-Hinweise nur gegen Attrappen
ab. Es wird nichts veröffentlicht, kein Bezahldienst aufgerufen und keine
Verbindung zu einem Produktionsserver aufgebaut.

Am Ende steht eine Zeile PROBE mit Laufzeit, CPU-Zeit, RAM-Spitze des
Prozessbaums und der größten Datenmenge im Probelauf-Ordner.
"""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parent / "test_live_pipeline.py"
sys.exit(runpy.run_path(str(TARGET), run_name="__main__"))
