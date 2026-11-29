# PeakCut-Roadmap

Stand: 29. November 2026. Grundlage ist [STATUS.md](STATUS.md). Abgehakt sind Pull Request #11, die ruhigen Bildfenster, Aufbewahrung, die Plattenbremse, zwei Aufnahmeplätze, das Schließen von Pull Request #2, die lokalen Trigger-Wörter im Gaming-Pfad und die Untertitel-Entscheidung für gemischten Ton.

Jede Zeile ist eine Aufgabe zum Abhaken. Aufwand meint den Umfang der Änderung, keine Kalenderdauer.

- **klein:** ein vorhandenes Modul, Tests daneben, kein neues System
- **mittel:** mehrere Module oder ein neues Signal, mit Tests
- **groß:** neues Verhalten über Plattformen oder eine andere Maschine

**Kosten** und **Server** sind getrennt, weil beides eine Freigabe braucht. „Kosten: keine“ heißt kein neuer Vertrag. Ein vorhandener KI-Key kann trotzdem mehr Aufrufe erzeugen. „Server: nein“ heißt, der Code kann hier entstehen und getestet werden, ohne den Produktionsserver anzufassen. Ausrollen bleibt ein eigener Schritt.

Nichts davon legt einen Bezahldienst an, postet ein Video oder schaltet einen echten Buffer-, Discord- oder TikTok-Aufruf scharf. Live-Abnahme nur mit einem Stream, dessen Aufnahme und Weiterverwendung erlaubt ist.

## Zuerst

- [x] **Ruhige Gaming-Momente mit einem gedeckelten Bildaufruf.** Erledigt in diesem Stand, anstelle von Pull Request #9. Gameplay, Watchlist und Watch-Aufnahmen behalten Lautstärke und Twitch-Chat. Zusätzlich geht etwa alle 90 Sekunden ein lokaler Blick über das letzte Fenster. Ein stilles Bild verbraucht keinen Aufruf. Ein bewegtes Bild geht höchstens alle 10 Minuten und höchstens 6-mal pro rollender Streamstunde an den schon eingestellten KI-Key, Wiederholungen inklusive (`PEAKCUT_QUIET_REVIEWS_PER_HOUR`, Standard 6; `PEAKCUT_QUIET_REVIEW_INTERVAL`, Standard 600). 0 schaltet die Extra-Aufrufe aus. Ist das Kontingent voll oder will der Dienst länger als zwei Minuten warten, wird das Fenster verworfen. Die Aufnahme und die Sprung-Prüfung laufen weiter. Kein Transkript, kein Zitat, der Hook ist eine feste Bezeichnung, und der Schnitt muss auf einem der fünf Bilder liegen. #9 nicht mergen: sein Zähler gilt auch für Sprung, Facecam und Talk, und ein volles Kontingent lässt Kandidaten bis zu einer Stunde liegen. Schließen von #9 bleibt ein eigener Schritt.
  - Aufwand: mittel
  - Kosten: höchstens 6 zusätzliche Bildaufrufe pro Streamstunde am Standard. Kein neuer Anbieter. Stille Stellen zählen nicht.
  - Server: nein, bis der Stand bewusst ausgerollt wird

- [x] **Update-Prüfung und Dashboard-Links auf diesen Fork stellen.** Erledigt in Pull Request #11. `PEAKCUT_REPO` (Standard `drerie222/peakcut`) ist die eine Stelle für die Update-Prüfung und den Stern-Button. `.env.example` und das Hetzner-Profil setzen sie. Die älteren Namen `PEAKCUT_UPDATE_REPO` und `PEAKCUT_REPO_URL` gelten, wenn `PEAKCUT_REPO` leer ist. Der Follow-Link bleibt, weil kein eigener Zielkanal feststeht. Die Prüfung vergleicht Commits, nicht Releases, und bleibt still, wenn der Branch oder das Netz nicht antwortet (`M1`).
  - Aufwand: klein
  - Kosten: keine
  - Server: nein. Wirkt dort erst nach dem nächsten Deploy, und der braucht Freigabe

- [x] **Zuschauerzahl in der Watchlist behalten und in die Auswahl geben.** Erledigt auf diesem Branch. `studio/watchlist.py` speichert die Zahl aus `studio/profiles.py`. `studio/selection.py` gibt höchstens 12 Punkte dazu: 1.000 Zuschauer sind 4, 100.000 sind die Decke. Das ist weniger als ein Prioritätsschritt (15) und weniger als die Wechsel-Schwelle (25). Eine fehlgeschlagene Abfrage behält die letzte Zahl. Die Watchlist zeigt sie.
  - Aufwand: klein
  - Kosten: keine
  - Server: nein

- [x] **Tote Schalter `auto_jump_pct` und `_chat_spike`, und die festen Testzahlen.** Erledigt in Pull Request #11. `auto_jump_pct` (Standard 60, Grenzen 20 bis 300) ist die Schwelle in `_watch_spikes` und steht im Creator-Setup. `_chat_spike` ist entfernt. `GAMING.md` nennt `_watch_spikes`. `HETZNER.md` und `docs/OPERATIONS.md` verweisen auf `python tests/run.py` statt auf 623 und 642 (`M5`).
  - Aufwand: klein
  - Kosten: keine
  - Server: nein

- [x] **`brain.find_live_clips` entfernt.** Die Funktion hatte keinen Aufrufer (`M5`). Sie schickt ein Transkript an die KI und würde daraus Zitate und Hooks bauen. Das gehört nicht zum lokalen Trigger, der die Wörter gerade nicht behält. Der Rest der alten Zeile zu toten Schaltern und Testzahlen ist in Pull Request #11 erledigt.
  - Aufwand: klein
  - Kosten: keine
  - Server: nein

- [x] **Pull Request #2 schließen, nicht mergen.** Geschlossen am 28. November 2026, nicht gemergt. Die Discord-Nachrichten sind auf `main`. Der Branch bleibt der Stand vom 18. November (`N3`).
  - Aufwand: klein, nur GitHub
  - Kosten: keine
  - Server: nein

## Danach

- [x] **Ablauf für fertige Clips.** Erledigt auf diesem Branch. Auf dem kleinen Profil: Rohdateien 168 Stunden (`PEAKCUT_RAW_RETENTION_HOURS`), gewöhnliche fertige Clips 336 Stunden (`PEAKCUT_CLIP_RETENTION_HOURS`), Prüfung, offene Freigabe und Buffer-Entwürfe 720 Stunden (`PEAKCUT_CLIP_HOLD_HOURS`). Dazu ein Ordnerbudget von 40 GB (`PEAKCUT_STORAGE_BUDGET_GB`). 0 schaltet die jeweilige Frist aus. Unter der Budget- oder Plattengrenze gehen die ältesten gewöhnlichen Dateien zuerst, Entwürfe nicht vor ihrer Frist. **Settings → Storage** und das Log nennen, was entfernt wurde. Wirkt auf einem laufenden Server erst nach dem Deploy. Vorher das Backup aus `docs/OPERATIONS.md`.
  - Aufwand: mittel
  - Kosten: keine
  - Server: ja, sobald der Stand auf dem Volume läuft. Vorher Freigabe

- [x] **Untertitel für gemischten Ton: Live-Ton behalten, keine geratenen Sprecher.** Erledigt in diesem Stand. `studio/render.py` `soundtrack_args` legt die erste Audiospur in den Clip, den Mix, den die Zuschauer gehört haben. Eine spätere Spur bleibt die Mikrofonquelle für Wörter und ersetzt den Mix nicht. Fehlt sie, bleibt der Mix hörbar und die Untertitel leer (`mic_unavailable`), ohne auf die erste Spur als Text auszuweichen. `speaker.mix_words` liefert für einen Mix keine Wörter. Zwei mittig gemischte Stimmen haben kein Seitensignal. Eine einzelne Spielfigur hat eine ruhige Tonhöhe wie der Streamer (im synthetischen Versuch 102 Hz gegen 165 Hz). Ohne hinterlegte Stimme kann man die tiefere nicht verwerfen. `dialoguenhance` ließ einen eingelegten Spielton stehen und läuft im Render nicht. Ein Konfidenzwert sagt nur, dass die Wörter deutlich waren. Parakeet auf demselben Mix bleibt der Versuch in `docs/OPERATIONS.md`: beide Sätze in einem Atemzug. Die Entscheidung im Render liest den Mix nicht und lädt kein zweites Modell. Die ruhigen Fenster und die Trigger-Wörter behalten den Mix weiter nicht als Untertitel, Zitat oder Hook. Der Editor sagt, dass der Ton da ist und die Untertitel aus bleiben (`H3`).
  - Aufwand: mittel
  - Kosten: keine
  - Server: nein

- [x] **Live-Transkript im Gaming-Pfad nur für Trigger behalten.** Erledigt in diesem Stand. `_transcribe_step` hört auf Gaming- und Watchlist-Aufnahmen „clip that“, „clip it“ und die Trigger-Wörter des Creators mit dem Sprachmodell, das schon auf dieser Maschine liegt (`PEAKCUT_GAMING_TRIGGERS`, Standard an). Ein Treffer öffnet einen Clip um diesen Moment. Die Wörter werden nicht gespeichert und nicht als Untertitel, Zitat oder Hook benutzt. Dieselbe eine Modellkopie wird wiederverwendet; ist sie belegt, wird keine zweite gestartet. Liegt das Audio weiter als ein kurzes Fenster zurück, wird der ältere Rest übersprungen, damit die Aufnahme nicht wegen des Rückstands stoppt. Dieselbe 45-Sekunden-Pause und die Grenze von drei wartenden Clips gelten weiter. `0` schaltet das Hören aus und verwirft das Audio wie zuvor (`H3`).
  - Aufwand: mittel
  - Kosten: etwas CPU auf dem einen ASR-Thread. Kein neuer Dienst, kein zusätzlicher KI-Aufruf
  - Server: nein. Die eine Modellkopie auf 4 GB bleibt die einzige

- [ ] **Qualitätsstufe, wenn die CPU Luft hat.** Heute immer `veryfast`, CRF 21, ein Lautheitsdurchgang, im Hetzner-Profil 24 fps (`M6`). Erst messen (`tests/benchmark_small.py` auf einer Kopie der Server-Limits), dann höchstens das Preset oder einen zweiten Lautheitsdurchgang anbieten, wenn `load.busy()` falsch ist. Die 24 fps auf dem kleinen Server nicht nebenbei anheben.
  - Aufwand: mittel
  - Kosten: keine
  - Server: nein für den Versuch mit synthetischem Material. Eine andere fps- oder Preset-Vorgabe im Compose braucht Freigabe

- [ ] **Review-Schlange im Dashboard enger an den Betrieb legen.** Kandidaten, Ablehnungsgrund, 429-Wartezeit und Buffer-Status gibt es schon (`docs/OPERATIONS.md`). Als Nächstes eine einzige Liste „wartet auf dich“: zurückgehaltene Entwürfe, fehlgeschlagene Schritte mit **Retry**, volle Platte. Weiter kein Autopost.
  - Aufwand: mittel (`web/index.html`, vorhandene API)
  - Kosten: keine
  - Server: nein

## Größer, erst nach den kurzen Schritten

- [ ] **Chat jenseits von Twitch.** YouTube und Kick liefern heute nur Bild und Lautstärke, plus die gedeckelten ruhigen Bildfenster bei erkanntem Spiel. Ein Chat-Signal dort wäre der größte Zuwachs nach diesen Fenstern und der Zuschauerzahl. Twitch-Helix oder ein YouTube-Live-Chat braucht eine Entwickler-Anmeldung beim jeweiligen Anbieter, Kick oft eine instabile inoffizielle Quelle. Nichts davon in diesem Schritt anlegen.
  - Aufwand: groß
  - Kosten: in der Regel keine Nutzungsgebühr, aber ein Entwicklerkonto und laufende Pflege, wenn die inoffizielle Quelle kippt
  - Server: nein bis zum Ausrollen

- [ ] **Bildprüfung öfter, innerhalb des vorhandenen Kontingents.** Die ruhigen Fenster sind der erste Schritt und bleiben bei 6 Aufrufen pro Streamstunde, solange niemand den Wert höher setzt. Danach erst entscheiden, ob mehr JPEG-Streifen pro Stunde den Key rechtfertigen. Kein zweites Vision-Abo parallel aufmachen. Spielzustand (Killfeed, Minimap, Mission) ist ein eigenes Modell und hier kein nächster Schritt.
  - Aufwand: groß
  - Kosten: mehr Verbrauch des vorhandenen Keys. Ein neues Vision-Abo nur nach separater Freigabe
  - Server: nein

- [x] **Zweiter Aufnahmeplatz auf dem kleinen Profil, nach Messung.** Erledigt auf diesem Branch. Zwei Echtzeit-Kopien eines synthetischen 1080p30-Stroms plus ein `veryfast`-Render auf zwei CPUs: die Kopien brauchten je etwa 1 % eines Kerns und 53 MiB, der Render etwa einen Kern und 322 MiB. Zusammen blieben die Kopien in Echtzeit, der Render brauchte 5,3 statt 4,8 CPU-Sekunden. Der Standard ist `PEAKCUT_MAX_LIVE=2` (und ebenso pro Konto im Hetzner-Profil). Drei und mehr Plätze bleiben aus. Der Render läuft weiter allein; eine volle Warteschlange überspringt den Moment, statt die Aufnahme zu blockieren. Unter `PEAKCUT_DISK_TIGHT_GB` (16 im Hetzner-Profil) läuft nur eine Aufnahme.
  - Aufwand: mittel
  - Kosten: keine
  - Server: nein für die Messung. Der neue Standard gilt dort erst nach dem Deploy, und der braucht Freigabe

- [ ] **Hardware-Encoding nur zusammen mit der größeren Maschine.** NVENC und VAAPI kommen im Code nicht vor. QSV ist abgeschaltet, solange `PEAKCUT_LOW_RESOURCE` an ist. Auf dem aktuellen Hetzner-Profil gibt es keine GPU. Ein Encoder-Pfad lohnt erst, wenn die Maschine einen hat.
  - Aufwand: groß
  - Kosten: GPU-Maschine
  - Server: ja

- [ ] **Veröffentlichen bleibt aus, bis ein eigener Modus drei Dinge hat:** ein Opt-in pro Clip, eine festgehaltene Rechte-Entscheidung und ein Protokoll, wer wann wohin geschickt hat. `GAMING.md` beschreibt diesen Modus als Zukunft. Watchlist-Clips bleiben Buffer-Entwürfe. Direkte YouTube-, Instagram- und TikTok-Posts bleiben im Hetzner-Profil aus (`PEAKCUT_DRAFT_ONLY`).
  - Aufwand: groß
  - Kosten: die Plattform-Apps aus `DEPLOY.md`, falls Direktpost irgendwann erlaubt wird. Jetzt nicht anlegen
  - Server: ja, sobald ein öffentlicher Post das echte Konto trifft

## Abnahme, bevor der nächste Stand auf den Server geht

- [ ] **Ein erlaubter Kurztest, wie `docs/OPERATIONS.md` ihn beschreibt.** Ein Kanal, geschlossener Browser, Auflösung und Bitrate, zwei getrennte Ereignisse, ein Buffer-Entwurf und die Kontrolle, dass kein zweiter Entwurf entsteht, Discord nur in den vorgesehenen Kanal. CPU, RAM und freie SSD daneben notieren. Kein zweiter Kanal, bis dieser eine Durchlauf sitzt.
  - Aufwand: mittel, Betrieb
  - Kosten: der vorhandene KI-Key und der vorhandene Buffer-Kanal, wenn der Entwurf gewollt ist
  - Server: ja. Nur nach Freigabe, mit Backup davor

- [ ] **Backup-Weg aus `docs/OPERATIONS.md` einmal trocken lesen und die Volume-Namen gegen `docker compose ls` halten**, bevor irgendein Update auf dem Server läuft. Diese Roadmap ändert den Server nicht.
  - Aufwand: klein
  - Kosten: keine
  - Server: nur lesen, und auch das erst nach Freigabe

## Bewusst nicht als Nächstes

- Autopost von Watchlist-Clips auf TikTok, YouTube oder Instagram.
- Sprecher-Erkennung auf dem gemischten Spielton. Gemessen und nicht eingebaut: Seitensignal, Tonhöhe, `dialoguenhance` und das vorhandene Parakeet können eine Spielfigur oder einen gesungenen Satz nicht vom Streamer trennen. Siehe die erledigte Zeile zu gemischtem Ton.
- 30 parallele Aufnahmen auf 2 vCPU und 4 GB. Zwei Plätze sind der gemessene Standard, nicht dreißig.
- Ein neuer Bezahldienst (zweiter KI-Anbieter, Hosting-Transkript, Publish-API), solange der vorhandene Key und Buffer-Entwürfe nicht an einem erlaubten Stream gemessen sind.
- Den Produktionsserver aus einem Agenten-Lauf heraus aktualisieren.
