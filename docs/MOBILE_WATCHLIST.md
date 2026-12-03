# Watchlist auf dem iPhone

Auf schmalen Viewports teilten sich Streamstatus und Highlights ein Grid mit `1fr auto`. Die automatisch bemessene Diagnosespalte konnte fast die gesamte Breite belegen. Im 390-Pixel-Test mit langen Namen und deutschsprachigen Diagnosen war der Streamstatus nur 12 Pixel breit und 1.203 Pixel hoch.

Bis 640 Pixel hat jede Zeile eine einzelne, flexible Spalte. Name, Status, Highlights und Aktionen können die Kartenbreite nutzen. Lange Diagnosen umbrechen innerhalb ihres Bereichs. Aktivieren und Bearbeiten haben mindestens 44 Pixel hohe Touch-Ziele. Auf Desktop bleibt die Tabelle erhalten.

[Vorher](examples/watchlist-mobile-before.jpg) · [Nachher](examples/watchlist-mobile-after.jpg)

Der Browsertest verwendet dieselben synthetischen Inhalte bei 320, 375, 390, 430, 640 und 1.000 Pixeln und prüft lesbare Layoutmaße, die geöffneten Diagnosen, Touch-Ziele und die Clipvorschau. Auf 390 Pixeln prüft er auch die vier benachbarten Ansichten auf horizontalen Seitenüberlauf. Die Screenshots stammen aus Chromium. WebKit in CI ergänzt den Test. Ein echtes iPhone ist eine separate Abnahme.

## Andere Stapel-Tabellen

Dieselben Handy-Regeln gelten für jede Tabelle mit der Klasse `stack`, nicht nur für die Watchlist. Die Post-Warteschlange auf der Startseite ist die andere. Unter 640 Pixeln wird sie wieder eine Karte: der Clip-Titel über die ganze Breite, Status, Creator, Konto und Aufrufe in zwei Spalten darunter, die Aktion in einer eigenen Zeile. Lange Namen umbrechen. Zwischen 320 und 430 Pixeln gibt es keinen seitlichen Überlauf. Ab 641 Pixeln bleibt die gewöhnliche Tabelle. Die Watchlist behält ihre eine Spalte, den Umbruch und die 44-Pixel-Ziele.

`tests/test_post_queue_mobile.cjs` prüft das mit einer lokalen Übersicht. Es gibt keinen Aufruf an Buffer, TikTok oder ein echtes Konto. Chromium und WebKit laufen beide in der GitHub-Action.

## Hetzner-Deploy und Rollback

Vor dem Deploy einen grünen PR-Stand sowie den aktuellen Commit und eine funktionierende Sicherung erfassen. Das bestehende Compose-Profil, die Volumes und `.env` weiterverwenden. Bei pausierten Aufnahmen gemäß [Hetzner-Anleitung](../HETZNER.md) ausschließlich den App-Container aus dem freigegebenen Commit neu bauen. Nach dem Healthcheck die Watchlist in Safari öffnen, eine Diagnose aufklappen und die Bedienfläche kontrollieren. Für den Rollback den zuvor notierten Commit mit demselben Compose-Profil erneut als App bauen. Die Änderung benötigt keine Datenmigration.
