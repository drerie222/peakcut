# Entertainment-Qualität 2.0

## Auswahl und Freigabe

Neue automatische Gaming- und Watchlist-Kandidaten laufen durch dieselbe Bewertung. Zuvor konnten Sprünge direkt zu einem vom Modell bewerteten Gesamtfenster führen. Ruhige Fenster hatten eine getrennte Bildprüfung. PeakCut verwendet jetzt zeitlich eingeordnete Bildproben, gegebenenfalls kurze lokale Transkription und zusammengefasste Lautstärke- und Chat-Zahlen. Gemischter Ton bleibt unzugeordnet. Die vorhandenen Sprecher- und Untertitelregeln gelten für den Export. Allgemeine gesprochene Clip-Anfragen werden zu Prüfsignalen. Manuelle Buttons und ausdrücklich eingerichtete eigene Auslöser bleiben verfügbar.

Die Punktzahl berechnet PeakCut aus dem Modellurteil. Unterhaltung zählt 30 %, Humor 10 %, Überraschung 10 %, Kontext 20 %, Höhepunkt 20 % und Schnitt 10 %. Die Reihenfolge und Lage von Einstieg, Entwicklung, Höhepunkt und Reaktion müssen zum abgefragten Material passen. Kontext, Höhepunkt und Schnitt benötigen jeweils ihren Mindestwert. Eine als unsicher bewertete Szene bleibt ohne automatischen Clip. Ein bereits höher eingestelltes Creator-Minimum gilt zusätzlich.

Die bestehende Prüfung von Format, Dauer und Startframes bleibt aktiv. Für die neuen automatischen Ergebnisse prüft PeakCut auch das Schlussfenster, decodiert den Ton rund um den Höhepunkt und prüft die Untertitel-Zeitmarken. Die ursprüngliche Facecam-Erkennung bestimmt weiter die Position. Wenn eine Prüfung fehlschlägt, bleibt das Ergebnis im Editor zur Durchsicht. Es löst weder eine Fertigmeldung noch einen Buffer-Entwurf aus. Gute und schlechte Bewertungen mit optionalen Gründen werden pro gerenderter Version im Job gespeichert. Sie ändern die Schwellenwerte nicht automatisch.

| Variable | Startwert |
| --- | ---: |
| `PEAKCUT_ENTERTAINMENT_UNCERTAIN` | 40 |
| `PEAKCUT_ENTERTAINMENT_GOOD` | 70 |
| `PEAKCUT_ENTERTAINMENT_STRONG` | 85 |
| `PEAKCUT_ENTERTAINMENT_STRUCTURE` | 55 |
| `PEAKCUT_ENTERTAINMENT_SPEECH_SECONDS` | 48 s, mit 0 abschaltbar |

Das vorhandene Gemini-Limit und die Grenzen für ruhige Reviews gelten weiter. Ein Kandidat benötigt im Normalfall eine einzelne Bildanfrage. Auswertungsgleiche Bild- und Sprachdaten werden vor einem weiteren Aufruf übersprungen. Für Tests und ein kleines Produktionskontingent die tatsächlich verfügbare Quote in den vorhandenen AI-Variablen konfigurieren.

## Vergleich und Grenzen

Sieben reproduzierbare Modellantworten wurden den bisherigen Regeln und der neuen Bewertungslogik vorgelegt. Die bisherigen Regeln ließen alle sieben Kandidaten passieren. Die neue Regel ließ die drei vorgesehenen Highlights passieren und hielt die vier Test-Fehlalarme zurück. Beide Pfade bekamen dieselben Antworten mit je sieben simulierten Modellaufrufen. Gesonderte Tests prüfen Wiederaufnahme bei 429, Duplikate, Speicherung von Bewertungen und den Ausschluss fehlerhafter Renderings. Diese Messung prüft die Regeln auf kontrollierten Eingaben. Die Trefferquote eines echten Gemini-Modells oder eines echten Streams lässt sich daraus nicht ableiten.

```bash
python tests/test_entertainment_quality.py
python tests/test_quiet_reviews.py
python tests/run.py
CHROMIUM_PATH=/usr/bin/chromium node tests/test_layout_editor.cjs
```

Der Lasttest verwendet ein bereits installiertes lokales INT8-Modell und synthetisches Material. Die Gemini-Antwort ist simuliert. Auf Linux können zwei verfügbare CPUs für den Versuch festgelegt werden.

```bash
(
  ulimit -v 2883584
  PEAKCUT_MODELS="$PWD/data/models" PEAKCUT_BENCH_1080P60=1 \
    PEAKCUT_ASR_THREADS=1 PEAKCUT_ASR_COPIES=1 PEAKCUT_FFMPEG_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PEAKCUT_MIN_FREE_RAM_GB=0.55 \
    taskset -c 0,1 python tests/benchmark_small.py --entertainment
)
```

Die Medienprüfung erkennt bestimmte Strukturfehler und defekte Ausschnitte. Sie bestätigt nicht Wort für Wort die semantische Korrektheit einer ASR-Transkription. Kurze Ereignisse zwischen Stichproben, Sichtbarkeit kleiner Facecams und die Qualität bei echten gemischten Audiotracks bleiben Teil der Live-Abnahme. Ältere Clips, manuelle Clips und der separate VOD-Pfad verwenden ihre bisherigen Regeln.

## Hetzner-Deploy und Rollback

Den laufenden Commit und die Sicherung erfassen. Aufnahmen vor dem Wechsel kontrolliert anhalten. Nach bestandenem Staging-Test gemäß [Hetzner-Anleitung](../HETZNER.md) ausschließlich den App-Container aus dem freigegebenen Commit mit der bestehenden Compose-Konfiguration bauen. Nach dem Healthcheck eine kurze genehmigte Aufnahme ohne öffentliche Veröffentlichung verwenden. Im Editor Score, Reaktion, Abspieldauer, Untertitel und die Bewertung eines freigegebenen Clips prüfen. Für den Rollback den vorherigen Commit mit dem gleichen Compose-Profil erneut als App bauen. Volumes und `.env` bleiben beim bestehenden Compose-Projekt. Die Änderung benötigt keine neue Datenbanktabelle.
