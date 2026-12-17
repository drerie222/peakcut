# PeakCut-Roadmap

Stand: 17. Dezember 2026. Grundlage ist [STATUS.md](STATUS.md). Abgehakt sind Pull Request #11, die ruhigen Bildfenster, Aufbewahrung, die Plattenbremse, zwei Aufnahmeplätze, das Schließen von Pull Request #2, die lokalen Trigger-Wörter, der behaltene Live-Mix, Sprecher-Untertitel nur bei passendem Stimmabdruck, die klarere Kodierung, wenn die CPU Luft hat, die drei offenen Punkte M2–M4 vor dem ersten Deploy, das Kartenlayout der Post-Warteschlange auf dem Telefon, die Liste „Wartet auf dich“, der öffentliche Live-Chat von YouTube und Kick, das automatische Clippen neu veröffentlichter Videos und VODs, die faire VOD-Warteschlange an aktiven Tagen, die Startprüfung `python -m studio.doctor`, der synthetische Gesamtweg vom Stream bis zum Entwurf, die Härtung dieser neuen Wege vor dem ersten Deploy (Pull Request #27), die stabile Facecam-Messung, das lokale Chat-Reaktionssignal, und das Chat-Replay in der VOD-Momentauswahl.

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

- [x] **Offene Punkte M2–M4 vor dem ersten Deploy schließen.** Erledigt auf diesem Branch. Ohne Anmeldung startet PeakCut nur noch auf diesem Computer (`127.0.0.1`, `::1`, `localhost`). Eine andere Adresse bricht den Start ab und beantwortet auch keinen Request, solange `PEAKCUT_ALLOW_OPEN_BIND` nicht genau `1` ist (`M3`). `X-Forwarded-For` gilt nur noch, wenn `PEAKCUT_TRUST_PROXY=1` ist und die Verbindung von einem Proxy in `PEAKCUT_TRUSTED_PROXIES` kommt. Ohne diese Liste zählt nur dieser Rechner. Das Docker-Image nennt zusätzlich die privaten Netze, lässt aber das eigene Gateway aus, damit ein veröffentlichter Port die Adresse für die Ratenbegrenzung nicht erfinden kann. Caddy im selben Netz bleibt vertrauenswürdig (`M4`). Der öffentliche Buffer-Link `/pub/buffer/{token}.mp4` gilt 24 Stunden (`PEAKCUT_BUFFER_LINK_HOURS`, 1 bis 168), und er endet früher beim Widerruf, beim Löschen oder Neutrendern des Clips und wenn eine Statusprüfung den Entwurf als veröffentlicht sieht (`M2`). Compose und Caddyfile sind unverändert. Ein schon laufender Entwurf behält seinen Link für eine Lebensdauer ab dem Update, nicht für immer.
  - Aufwand: klein
  - Kosten: keine
  - Server: nein für den Code. Wirkt dort erst nach dem Deploy, und der braucht Freigabe. Danach keine neue Pflicht-Variable. Wer hinter einem Proxy auf dem Host jede Besucheradresse behalten will, setzt `PEAKCUT_TRUSTED_PROXIES` auf das Gateway, und nur weil der Port an `127.0.0.1` gebunden ist.

- [x] **Pull Request #2 schließen, nicht mergen.** Geschlossen am 28. November 2026, nicht gemergt. Die Discord-Nachrichten sind auf `main`. Der Branch bleibt der Stand vom 18. November (`N3`).
  - Aufwand: klein, nur GitHub
  - Kosten: keine
  - Server: nein

## Danach

- [x] **Neu veröffentlichte Videos und VODs der Watchlist automatisch clippen.** Erledigt auf diesem Branch, als Antwort auf die Bitte vom 8. Dezember 2026, nicht nur Live-Streams zu schneiden. Für jeden eingeschalteten Watchlist-Kanal merkt sich PeakCut beim ersten erfolgreichen Blick, welche Videos schon online sind, und legt danach jedes neue Upload und jede neue abgeschlossene Sendung genau einmal in die vorhandene Video-Warteschlange. Ein Neustart liest diese Ids und die schon angelegten Jobs, damit nichts zweimal geladen wird. Der Job ist derselbe wie bei einem eingefügten Link: Highlights, Schnitt, Hochformat 9:16, Untertitel nach den vorhandenen Gaming-Regeln, und ein Buffer-Entwurf, wenn die Watchlist-Prüfung besteht und ein Score über 0 liegt. Es wird nichts veröffentlicht. Die Arbeit nimmt keinen Aufnahmeplatz. Sie startet nicht, wenn eine Live-Aufnahme läuft, ein Kanal noch einen Platz braucht, die Platte an der Reserve oder im engen Bereich ist, das Ordnerbudget voll ist oder der Prozessor beschäftigt ist. Läuft die Verarbeitung schon und ein Kanal geht live, darf die Aufnahme trotzdem starten, und das Video tritt an der nächsten Stelle zurück. `PEAKCUT_VOD_WATCH=0` schaltet den ganzen Gang aus. YouTube ist der öffentliche RSS-Feed, ohne Schlüssel. Steht die Kanal-Id im Link, reicht das. Ein Handle wird mit `PEAKCUT_YOUTUBE_API_KEY` über die offizielle Data API aufgelöst. Ohne diesen Schlüssel liest PeakCut die öffentliche Kanalseite, dieselbe Art Abruf wie der Live-Check. Das ist kein dokumentierter API-Vertrag und kann sich ändern oder gesperrt werden. `PEAKCUT_YOUTUBE_VOD=0` schaltet YouTube aus. Twitch nimmt die offizielle Helix-Liste, wenn `PEAKCUT_TWITCH_CLIENT_ID` und `PEAKCUT_TWITCH_CLIENT_SECRET` beide gesetzt sind. Das ist ein kostenloses Anwendungs-Paar und kein Pflicht-Schlüssel. Fehlt es, oder antwortet Helix nicht, gilt dieselbe öffentliche Web-Abfrage wie beim Live-Check. Die ist inoffiziell. `PEAKCUT_TWITCH_VOD=0` schaltet Twitch aus. Kick liest die öffentliche Videoliste auf demselben Host wie der Live-Check. Auch das ist kein dokumentierter Vertrag. `PEAKCUT_KICK_VOD=0` schaltet Kick aus. Der erste Blick holt die Geschichte des Kanals nicht nach. Eine Sendung, die schon als Live aufgenommen wurde, wird nicht noch einmal als VOD geladen. Die pauschale Pause bei jeder laufenden Aufnahme und das kurze Listenfenster sind seit dem 17. Dezember 2026 durch die folgende Zeile ersetzt.
  - Aufwand: mittel
  - Kosten: keine. Kein Bezahldienst und kein neuer Pflicht-Schlüssel. Ein schon eingestellter KI-Key kann zusätzlich aufgerufen werden, wenn ein Video Momente findet.
  - Server: nein. Wirkt auf einem laufenden Server erst nach dem Deploy, und der braucht Freigabe

- [x] **Neue Videos auch an aktiven Tagen fair abarbeiten.** Erledigt auf diesem Branch, als Antwort auf H5. Eine laufende Aufnahme blockiert den Gang nicht mehr, solange ein Aufnahmeplatz frei ist und Prozessor, Speicher und Platte Luft haben. `load.busy()` deckt Prozessor und freien Speicher ab, die Platte die Reserve, den engen Bereich und das Ordnerbudget. Sind beide Plätze belegt, oder könnte ein eingeschalteter Kanal den freien Platz noch bekommen, wartet das Video. Braucht der Kanal den Platz, während ein Video schon läuft, tritt es an der nächsten Stelle zurück, wie bisher. Jedes neu gesehene Video kommt in eine Warteschlange in `vod_seen.json`, höchstens 30 Stück (`PEAKCUT_VOD_QUEUE_MAX`, 1 bis 60), auch wenn es aus den letzten etwa 15 Listeneinträgen rutscht. Die Kanäle wechseln sich ab, innerhalb eines Kanals das älteste zuerst. Ist die Schlange voll, fällt das älteste Video des vollsten Kanals weg. Älter als 72 Stunden (`PEAKCUT_VOD_MAX_AGE_HOURS`, 0 ohne Grenze, höchstens 336) wird es verworfen. Beides steht im Aktivitätslog und als Zeile auf der Watchlist. Pro Runde startet ein Video, weil Download und Render die schwere Arbeit bleiben. `PEAKCUT_VOD_WATCH`, `PEAKCUT_YOUTUBE_VOD`, `PEAKCUT_TWITCH_VOD`, `PEAKCUT_KICK_VOD` und `PEAKCUT_VOD_CHAT` gelten weiter. Ein Schalter, der nach dem Merken umgelegt wird, startet die schon wartenden Videos dieser Quelle nicht. Sie bleiben in der Schlange und fallen mit der Altersgrenze heraus. Der erste Blick holt die Geschichte nicht nach. Es wird nichts veröffentlicht.
  - Aufwand: mittel
  - Kosten: keine. Kein Bezahldienst. Ein schon eingestellter KI-Key kann auf Videos laufen, die früher stundenlang liegen geblieben wären.
  - Server: nein. Wirkt auf einem laufenden Server erst nach dem Deploy, und der braucht Freigabe

- [x] **Ablauf für fertige Clips.** Erledigt auf diesem Branch. Auf dem kleinen Profil: Rohdateien 168 Stunden (`PEAKCUT_RAW_RETENTION_HOURS`), gewöhnliche fertige Clips 336 Stunden (`PEAKCUT_CLIP_RETENTION_HOURS`), Prüfung, offene Freigabe und Buffer-Entwürfe 720 Stunden (`PEAKCUT_CLIP_HOLD_HOURS`). Dazu ein Ordnerbudget von 40 GB (`PEAKCUT_STORAGE_BUDGET_GB`). 0 schaltet die jeweilige Frist aus. Unter der Budget- oder Plattengrenze gehen die ältesten gewöhnlichen Dateien zuerst, Entwürfe nicht vor ihrer Frist. **Settings → Storage** und das Log nennen, was entfernt wurde. Wirkt auf einem laufenden Server erst nach dem Deploy. Vorher das Backup aus `docs/OPERATIONS.md`.
  - Aufwand: mittel
  - Kosten: keine
  - Server: ja, sobald der Stand auf dem Volume läuft. Vorher Freigabe

- [x] **Sprecher-Untertitel aus gemischtem Ton, nur wenn die Stimme zum Kanal passt.** Erledigt in diesem Stand. Der Clip spielt weiter den Live-Mix. Nur der fertige Clip (nicht die laufende Aufnahme) trennt Sprache und Spielbett mit Spleeter und vergleicht den Stimmabdruck. Schwelle 0.82 nach einer Messung auf zwei CPUs: dieselbe Stimme etwa 0.82–0.89, eine andere unter etwa 0.66, beide zugleich etwa 0.71. Ein zu lautes Bett (beide etwa 0.79) ergibt keine Untertitel. 90 Sekunden in 15-Sekunden-Stücken: 4,7 s, Spitze 787 MiB. Unter 1 GB frei wird übersprungen, der Ton bleibt. `PEAKCUT_AUDIBLE_CAPTIONS` ist aus. Trigger-Wörter werden nicht als Zeile behalten. Grenze: gemessen an zwei synthetischen Stimmen, nicht an echten, ähnlich klingenden Menschen (`H3`).
  - Aufwand: mittel
  - Kosten: keine. Modelle frei: Spleeter MIT, etwa 40 MB; WeSpeaker CAM++ Apache-2.0, etwa 28 MB. Einmal beim ersten Clip.
  - Server: nein

- [x] **Live-Transkript im Gaming-Pfad nur für Trigger behalten.** Erledigt in diesem Stand. `_transcribe_step` hört auf Gaming- und Watchlist-Aufnahmen „clip that“, „clip it“ und die Trigger-Wörter des Creators mit dem Sprachmodell, das schon auf dieser Maschine liegt (`PEAKCUT_GAMING_TRIGGERS`, Standard an). Ein Treffer öffnet einen Clip um diesen Moment. Die Wörter werden nicht gespeichert und nicht als Untertitel, Zitat oder Hook benutzt. Dieselbe eine Modellkopie wird wiederverwendet; ist sie belegt, wird keine zweite gestartet. Liegt das Audio weiter als ein kurzes Fenster zurück, wird der ältere Rest übersprungen, damit die Aufnahme nicht wegen des Rückstands stoppt. Dieselbe 45-Sekunden-Pause und die Grenze von drei wartenden Clips gelten weiter. `0` schaltet das Hören aus und verwirft das Audio wie zuvor (`H3`).
  - Aufwand: mittel
  - Kosten: etwas CPU auf dem einen ASR-Thread. Kein neuer Dienst, kein zusätzlicher KI-Aufruf
  - Server: nein. Die eine Modellkopie auf 4 GB bleibt die einzige

- [x] **Qualitätsstufe, wenn die CPU Luft hat.** Erledigt auf diesem Branch (`M6`). Gemessen mit `python tests/benchmark_small.py --quality` auf zwei CPUs, jedes ffmpeg auf 2816 MiB Adressraum. Quelle synthetisch (1080p30, etwa 8 Mbit/s, erzeugter Ton), Ausgabe 1080×1920, 24 fps, ein Thread, CRF 21, Full Gameplay mit Facecam. Für 8 Sekunden: `veryfast` 3,0 s und 295 MiB (49,35 dB), `faster` 4,3 s und 361 MiB (49,98 dB), `fast` 5,1 s und 427 MiB (50,01 dB), `medium` 4,8 s und 495 MiB (50,05 dB). 30 Sekunden: `veryfast` 10,4 s, `faster` 16,0 s, `medium` 17,8 s. Zwei Echtzeit-Kopien blieben neben `faster` in Echtzeit, gleichzeitige Spitze 464 MiB, mit dem zweiten Lautheitsdurchgang 467 MiB. Die Messung selbst dauerte 0,2 s. Ein wechselnd lauter Ton lag in der Quelle bei −5,77 LUFS und −0,92 dBFS True Peak. Ein Durchgang endete bei −13,11 LUFS, zwei Durchgänge bei −13,99 LUFS (Ziel −14) und −8,99 dBFS. Deshalb ist die freie Stufe `faster` plus zwei Durchgänge. `medium` lohnt den Speicher nicht. Ist `load.busy()` wahr, sind weniger als 1 GB frei oder ist die Platte an der harten Grenze, bleibt es bei `veryfast` und einem Durchgang. Wird es während der Messung eng, fällt dieser Clip zurück. Endet ein klarerer Clip bei vollem Prozessor, nimmt der nächste die gewöhnliche Stufe. `PEAKCUT_QUALITY_SPARE=0` schaltet die Stufe aus. Die 24 fps im Hetzner-Profil bleiben. Compose wurde nicht geändert. Wer die Stufe auf dem Server nicht will, setzt die Variable in der Umgebung; das ist ein eigener Schritt mit Freigabe.
  - Aufwand: mittel
  - Kosten: keine
  - Server: nein für die Messung. Der neue Standard gilt dort erst nach dem Deploy, und der braucht Freigabe

- [x] **Telefon-Layout der übrigen Stapel-Tabellen wiederherstellen.** Erledigt auf diesem Branch, nach der Watchlist in Pull Request #19. Die Handy-Regeln für `table.stack` galten nur noch für `#watch-rows`. Die Post-Warteschlange auf der Startseite wurde dadurch wieder eine enge Tabelle: bei 320 Pixeln war die Clip-Spalte 41 Pixel breit und die Zeile über 1.000 Pixel hoch, Abbrechen lag außerhalb des Bildschirms. Unter 640 Pixeln ist jede `table.stack` wieder eine Karte mit zwei flexiblen Spalten und dem Titel über die ganze Breite, ohne seitlichen Überlauf von 320 bis 430 Pixeln. Die Watchlist behält ihre eine Spalte, den Umbruch und die 44-Pixel-Ziele. Geprüft mit lokalem HTML und einer gemockten Übersicht, in Chromium und WebKit. Ein echtes iPhone bleibt eine eigene Abnahme.
  - Aufwand: klein
  - Kosten: keine
  - Server: nein

- [x] **Review-Schlange im Dashboard enger an den Betrieb legen.** Erledigt auf diesem Branch. **Wartet auf dich** ist eine Liste in der Navigation, mit Zähler. Sie sammelt gehaltene Clips mit dem fehlgeschlagenen Check, gehaltene Entwürfe, Buffer-Entwürfe zur Prüfung, fehlgeschlagenen Render und Export, Aufnahme-Fehlercodes, 429-Warten und eine Platte nahe der Reserve. Jede Zeile nennt den Grund und öffnet den Clip oder den Job. **Retry** gibt es für einen fehlgeschlagenen Render, einen fehlgeschlagenen Buffer-Export und einen fehlgeschlagenen Highlight-Schritt. Ein gehaltener Clip wird dort nicht freigegeben: das bleibt im Editor, von Hand. Die Liste postet nicht und legt keinen Entwurf an. `/api/status` und `/api/sync` liefern die Liste mit; eine unveränderte Sync-Antwort bleibt das Token. Die Telefonkarten aus Pull Request #19 bleiben: die Watchlist eine Spalte mit 44-Pixel-Zielen, jede andere `table.stack` zwei flexible Spalten.
  - Aufwand: mittel (`web/index.html`, vorhandene API)
  - Kosten: keine
  - Server: nein

## Größer, erst nach den kurzen Schritten

- [x] **Chat-Reaktionen, nicht nur die Menge.** Erledigt auf diesem Branch. Twitch, YouTube und Kick behalten den vorhandenen Leser. Zusätzlich sortiert PeakCut jede Zeile lokal in Lachen, Hype, Schock oder einen Clip-Wunsch, und eine kurze Zeile, die mehrere Personen gleich schicken, zählt als Welle. Danach ist der Text weg: gespeichert werden Zähler, und bei der Welle nur ein Hash. Ein Ausschlag gegen die eigene Grundlinie des Kanals, mit der vorhandenen Sprung-Schwelle `auto_jump_pct`, kann einen Kandidaten öffnen, auch wenn es nicht lauter wird. Eine Person zählt einmal. Ein Chat, der dauernd voller Emotes ist, bleibt auf seiner Grundlinie. Zwei Leute mit „clip it“ oder „clip that“ reichen auf einem ruhigen Kanal. Die Pause von 60 Sekunden und die Clip-Deckel gelten mit. Der Grund steht in der Sprung-Zeile, auf der Live-Karte und am Kandidaten (`Chat-Lachen`, `Chat-Hype`, `Chat-Schock`, `Chat-Clip`, `Chat-Welle`). `PEAKCUT_CHAT_REACTIONS=0` schaltet es aus. Die Startprüfung warnt, wenn der Wert weder 0 noch 1 ist. Kein neuer Dienst und kein zusätzlicher KI-Aufruf. Offen bleibt, was bei H1 schon galt: antwortet die Seitenquelle nicht, gibt es dieses Signal nicht, und ein echter Chat wurde hier nicht gelesen. Die Prüfungen füttern nur nachgebaute Zeilen.
  - Aufwand: mittel (ein Signal in den vorhandenen Wächter, Tests daneben)
  - Kosten: keine
  - Server: nein. Wirkt dort erst nach dem Deploy, und der braucht Freigabe

- [x] **Chat-Replay in der VOD-Momentauswahl.** Erledigt auf diesem Branch. Für eine abgeschlossene Twitch-Sendung und für eine YouTube-Livestream-Aufzeichnung liest PeakCut den öffentlichen Chat einmal mit, ohne Schlüssel und ohne Anmeldung. Gezählt werden Personen pro Sekunde, oder Nachrichten, wenn keine Id da ist, und dieselben Reaktionslabels wie live (Lachen, Hype, Schock, Clip-Wunsch, Welle). Die Schwelle ist `auto_jump_pct` gegen die Grundlinie dieses Videos, über dieselbe Rechnung wie der Live-Wächter, nicht über eine zweite Wortliste. Der Text und der Anzeigename werden nicht behalten. Die Lautstärke pro Sekunde war schon Teil der Auswahl und wird nicht ein zweites Mal gemessen. Ein Chat-Ausschlag markiert die Zeile im Transkript und kann bei Gameplay ein eigenes Fenster öffnen, wenn die Lautstärke diese Stelle nicht schon hat. Fehlt das Replay, antwortet der Dienst nicht oder kommt HTTP 429, stoppt der Abruf und die Auswahl läuft wie bisher weiter. Grenzen: 40 Seiten, 6000 Nachrichten, 20 Sekunden, 1,5 MB pro Chat-Seite und 2,5 MB für die eine YouTube-Seite. `PEAKCUT_VOD_CHAT=0` schaltet es aus. Kick hat diesen Leser nicht. Die Startprüfung warnt, wenn der Wert weder 0 noch 1 ist.
  - Aufwand: mittel (ein Signal in die vorhandene Auswahl, Tests daneben)
  - Kosten: keine. Kein Bezahldienst und kein Schlüssel
  - Server: nein. Wirkt dort erst nach dem Deploy, und der braucht Freigabe

- [x] **Chat jenseits von Twitch.** Erledigt auf diesem Branch, ohne Entwicklerkonto. YouTube- und Kick-Aufnahmen lesen den öffentlichen Live-Chat, den die jeweilige Watch-Seite schon benutzt, und zählen ihn wie Twitch: Personen, wenn eine Id lesbar ist, sonst Nachrichten. Dieselbe Sprung-Schwelle (`auto_jump_pct`) gilt. Kein Nachrichtentext und kein Anzeigename werden behalten. YouTube ist die Continuation der Live-Chat-Seite (`get_live_chat`), Kick seit Oktober 2026 das Gast-Websocket über Centrifugo (`web.kick.com`), nicht mehr der alte Pusher-Schlüssel. `PEAKCUT_YOUTUBE_CHAT` und `PEAKCUT_KICK_CHAT` stehen standardmäßig an; `0` schaltet die jeweilige Quelle aus. Ein Timeout, eine Sperre, ein unbekanntes Format oder fehlender Chat wird ein kurzer Code (`youtube_timeout`, `kick_http_403`, `youtube_format`, `kick_missing` und dieselbe Art Namen). Danach wird gewartet, die Pause wächst bis auf wenige Minuten, und die Aufnahme bleibt bei Lautstärke und den ruhigen Bildfenstern. Eine Verbindung pro Aufnahme, begrenzter Speicher, kein Browser. Offen bleibt: beide Quellen sind inoffiziell und können sich ändern oder sperren; ein echter Live-Nachweis an einem erlaubten Stream gehört zur Abnahme weiter unten und ist hier nicht gelaufen. Die Tests benutzen nur nachgebaute Antworten. Ob das Lesen der Seitenquelle gegen die Nutzungsbedingungen von YouTube oder Kick steht, ist eine Betriebsfrage: es ist dieselbe öffentliche Seite, aber kein dokumentierter API-Vertrag und kein Opt-in des Kanals.
  - Aufwand: mittel (ein neues Signal, Tests daneben)
  - Kosten: keine. Kein Entwicklerkonto, kein Bezahldienst
  - Server: nein. Wirkt dort erst nach dem Deploy, und der braucht Freigabe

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

- [x] **Startprüfung, bevor irgendetwas live geht.** Erledigt auf diesem Branch, auf dem Stand mit dem Live-Chat und den neuen Videos und VODs. `python -m studio.doctor` läuft lokal und im Container, ändert nichts und ruft keinen Dienst auf. Schlüssel werden nur auf Form geprüft. OK, WARNUNG und FEHLER sagen, was zu ändern ist. Ein FEHLER endet mit Exit-Code 1. `--hetzner` prüft auf dem Host die `.env` gegen `deploy/docker-compose.hetzner.yml`, einschließlich der 2 Stunden für Videos und der 6 Stunden für Live. `PEAKCUT_VOD_LOOKBACK` außerhalb von 1 bis 20, ein Schalter, der nicht 0 oder 1 ist, und ein halbes Twitch-Paar sind Warnungen. Die Serverplatte sieht der Befehl im Container. Dieselben Fehler und Warnungen stehen unter **Wartet auf dich**. Der Kurztest in `docs/OPERATIONS.md` beginnt damit.
  - Aufwand: klein
  - Kosten: keine
  - Server: nein

- [x] **Geschlossener Weg vom synthetischen Stream bis zum Entwurf.** Erledigt auf diesem Branch. `tests/test_live_pipeline.py` schickt 150 Sekunden lokal erzeugtes Bild, Facecam und Ton durch die echte Pipeline: Lautstärkesprung, danach ein Chat-Burst, Auswahl, 1080×1920-Render, eingebrannte Untertitel von der Mikrofonspur, ein Buffer-Entwurf pro Ereignis, kein zweiter Entwurf beim erneuten Export, Discord nur gegen eine Attrappe, Aufbewahrung. Nichts wird veröffentlicht, kein KI-Key und kein echtes Konto wird benutzt. Sechs Läufe: etwa 29,5 s Wandzeit, 34 s CPU, 435 MiB RAM, 274 MiB Platte. `python tests/probelauf.py` ist derselbe Weg und druckt diese Spitzen. Ein Fehler ist dabei behoben: endete der Stream zwischen Erkennung und Abschluss, fiel ein schon gemeldeter Sprung weg. Der Abschluss wartet jetzt auf diesen Sprung. Der Kurztest auf einem echten Stream bleibt der nächste Punkt.
  - Aufwand: mittel
  - Kosten: keine
  - Server: nein

- [x] **Facecam-Messung, die bei einem vollen Testlauf nicht von einem einzelnen Bild abhängt.** Erledigt auf diesem Branch. Eine Kamera mit Abstand zum Bildrand wird nicht mehr bis an den Rand verlängert. Die Kante wird aus mehreren Zeitpunkten gelesen, und ein Bildrand ohne eigene Linie zählt nicht als Kamerakante, wenn innen schon eine starke Kante liegt. Die synthetischen Testbilder haben einen festen Rausch-Seed; die Facecam-Bilder zusätzlich einen Encoder-Thread. Die Prüfung „Größe“ und „Höhe“ bleibt bei einem Pixel, und ein eigener Fall verlangt, dass die Lücke unter der Kamera Spiel bleibt.
  - Aufwand: klein
  - Kosten: keine
  - Server: nein

- [x] **Härtung von Chat, Videoliste, Startprüfung und dem synthetischen Stream-Weg.** Erledigt auf diesem Branch, nur an Stellen, die ein vorher fehlgeschlagener Test gezeigt hat. ffmpeg öffnet nur https-Adressen, keine Datei und kein privates Netz. Die Videoliste folgt einer Weiterleitung nur zu einem erlaubten Host. Ein Kick-Websocket mit Zeilenumbruch und ein Handshake ohne Accept-Wert werden abgelehnt. Ein automatisch angestelltes Video ohne bekannte Länge oder über dem Ordnerbudget wird nicht geladen; eines, das Budget oder Reserve sprengen würde, wartet. Ein laufender Download hält an, wenn eine Aufnahme oder die Platte die Maschine braucht. Nach einem Neustart steht die Video-Id unter dem kanonischen Kanallink. Die Startprüfung, die Chat-Pausen und der Abschluss eines schon erkannten Sprungs bleiben, wie sie sind: dort war kein bestätigter Fehler. Ein Hostname, der per DNS auf eine private Adresse zeigt, wird nicht aufgelöst.
  - Aufwand: klein
  - Kosten: keine
  - Server: nein

- [ ] **Ein erlaubter Kurztest, wie `docs/OPERATIONS.md` ihn beschreibt.** Ein Kanal, geschlossener Browser, Auflösung und Bitrate, zwei getrennte Ereignisse, ein Buffer-Entwurf und die Kontrolle, dass kein zweiter Entwurf entsteht, Discord nur in den vorgesehenen Kanal. CPU, RAM und freie SSD daneben notieren. Kein zweiter Kanal, bis dieser eine Durchlauf sitzt. Vorher kann `python tests/probelauf.py` denselben Weg mit synthetischen Medien auf der eigenen Maschine üben, und `python -m studio.doctor` sagt vorher, was an der Installation fehlt.
  - Aufwand: mittel, Betrieb
  - Kosten: der vorhandene KI-Key und der vorhandene Buffer-Kanal, wenn der Entwurf gewollt ist
  - Server: ja. Nur nach Freigabe, mit Backup davor

- [ ] **Backup-Weg aus `docs/OPERATIONS.md` einmal trocken lesen und die Volume-Namen gegen `docker compose ls` halten**, bevor irgendein Update auf dem Server läuft. Diese Roadmap ändert den Server nicht.
  - Aufwand: klein
  - Kosten: keine
  - Server: nur lesen, und auch das erst nach Freigabe

## Bewusst nicht als Nächstes

- Autopost von Watchlist-Clips auf TikTok, YouTube oder Instagram.
- Sprecher-Erkennung, die eine Spielfigur allein an der Tonhöhe oder an Parakeet festmacht. Der eingebaute Weg ist der Stimmabdruck nach der Trennung, mit der Grenze aus der Messung. Ein reines Raten auf dem Mix bleibt aus.
- 30 parallele Aufnahmen auf 2 vCPU und 4 GB. Zwei Plätze sind der gemessene Standard, nicht dreißig.
- Ein neuer Bezahldienst (zweiter KI-Anbieter, Hosting-Transkript, Publish-API), solange der vorhandene Key und Buffer-Entwürfe nicht an einem erlaubten Stream gemessen sind.
- Den Produktionsserver aus einem Agenten-Lauf heraus aktualisieren.
