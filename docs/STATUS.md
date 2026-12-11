# PeakCut-Bestandsaufnahme

Stand: 11. Dezember 2026. Grundlage ist `main` bei Commit `bdb9c3a` (*Harden chat, VOD downloads, and stream addresses before deploy*, Pull Request #27) und die Facecam-Korrektur darauf. #27 ist der Stand vom 10. Dezember 2026: Chat, Videoliste und Stream-Adressen. Die Facecam wird nicht mehr bis an den Bildrand verlängert, und die Kante wird aus mehreren Zeitpunkten gemessen, nicht aus einem einzelnen Bild. Darin enthalten bleiben der Live-Chat von YouTube und Kick, das Clippen neuer Videos und VODs, und der synthetische Weg vom Stream bis zum Entwurf. Ein Gaming-Clip mit nur einer gemischten Spur behält diesen Live-Ton. Untertitel daraus gibt es, wenn ein gespeicherter Stimmabdruck des Kanals passt. Hat die Maschine Luft, wird der Clip mit Preset `faster` und zwei Lautheitsdurchgängen kodiert; sonst bleibt es bei `veryfast` und einem Durchgang. Der übrige Text beschreibt den Stand davor, soweit die folgenden Absätze ihn nicht nachziehen. Am 2. Dezember 2026 sind die offenen Punkte M2, M3 und M4 geschlossen. Am 3. Dezember 2026 kommt die Liste „Wartet auf dich“ dazu. Am 4. Dezember 2026 liest eine laufende Aufnahme den öffentlichen Live-Chat von YouTube und Kick mit, ohne Schlüssel und ohne Anmeldung; ein Fehler dort wird ein kurzer Code, die Aufnahme bleibt bei Bild und Lautstärke. Am 5. Dezember 2026 kommt der geschlossene Weg von einem synthetischen Stream bis zum Buffer-Entwurf dazu (`tests/test_live_pipeline.py`). Am 9. Dezember 2026 kommen neu veröffentlichte Videos und abgeschlossene Sendungen der eingeschalteten Watchlist-Kanäle dazu. Sie laufen durch denselben Highlight-, Render- und Entwurfsweg wie ein eingefügter Link. Live-Aufnahmen bleiben vorrangig. Nichts wird veröffentlicht. Die Tabelle unten sagt, was jetzt gilt. Diese Datei beschreibt keinen laufenden Produktionsserver: es wurde keine Verbindung zu Hetzner aufgebaut, kein echtes Secret benutzt und nichts veröffentlicht.

Am 9. Dezember 2026 liegt auf diesem Stand die Startprüfung `python -m studio.doctor`. Sie läuft lokal und im Container, ändert nichts und ruft keinen Dienst auf. Fehlende oder zu alte ffmpeg-Fassungen, zu wenig freie Platte gegenüber Budget und Reserve, ein Studio ohne Anmeldung auf einer offenen Adresse, fehlendes `PEAKCUT_DRAFT_ONLY`, widersprüchliche Proxy-Werte, Schlüssel nur auf Form, unschreibbare Datenordner, Aufbewahrungswerte außerhalb der Grenzen und VOD-Werte außerhalb der Grenzen (`PEAKCUT_MAX_VIDEO_HOURS`, `PEAKCUT_MAX_LIVE_HOURS`, `PEAKCUT_VOD_LOOKBACK`, die Schalter und ein halbes Twitch-Paar) werden als OK, WARNUNG oder FEHLER genannt. Ein FEHLER endet mit Exit-Code 1. Dieselben Fehler und Warnungen stehen kompakt unter **Wartet auf dich**. Die Update-Prüfung folgt in einem Worktree jetzt der `gitdir`-Datei und dem gemeinsamen Git-Ordner (`commondir`); vorher blieb die laufende Version dort leer.

Am 10. Dezember 2026 sind Chat, Videoliste, Startprüfung und der synthetische Stream-Weg noch einmal auf bestätigte Fehler geprüft worden. Behoben ist, was ein fehlgeschlagener Test gezeigt hat: ffmpeg bekommt nur eine https-Adresse und keine Datei oder ein privates Netz; die Videoliste öffnet eine Weiterleitung nur, wenn der nächste Host erlaubt ist; ein Kick-Websocket mit Zeilenumbruch und ein Handshake ohne Accept-Wert werden abgelehnt; ein automatisch angestelltes Video ohne bekannte Länge oder über dem Ordnerbudget wird nicht geladen; eines, das Budget oder Reserve sprengen würde, wartet; ein laufender Download hält an, wenn eine Aufnahme oder die Platte die Maschine braucht; nach einem Neustart steht die Video-Id unter dem kanonischen Kanallink. Die Startprüfung, die Chat-Pausen und der Abschluss eines schon erkannten Sprungs hatten dabei keinen bestätigten Fehler. Ein Hostname, der per DNS auf eine private Adresse zeigt, wird nicht aufgelöst.

Am 11. Dezember 2026 ist die Facecam-Messung korrigiert. Eine Kamera, die den Bildrand nicht berührt, wurde bis an den Rand verlängert: der Rand zählt als Seite, ohne selbst eine Kante zu sein, und eine schmale Lücke lässt die Mitte des Kastens still aussehen. Die Ecke hieß dadurch „unten rechts“, obwohl unter der Kamera noch Spiel lag. Eine Seite, die sich wie das Spiel bewegt, während die Mitte still ist, gehört nicht mehr zur Kamera. Liegt innen eine starke eigene Kante und der Bildrand ist nur der Rahmen, endet der Kasten an dieser Kante. Das bleibt auch dann gültig, wenn ein neueres ffmpeg das Rauschen in der Lücke fast still kodiert. Die genaue Kante kommt aus dem Median mehrerer Zeitpunkte. Ein einzelnes Bild kann eine helle Spielkante neben die Kamera legen und den Kasten um ein Pixel verschieben; bei den Prüfungen „Größe“ und „Höhe“ liegt die erlaubte Abweichung bei genau einem Pixel. Die Testbilder für die Facecam, die Watchlist und den synthetischen Stream nutzen einen festen Rausch-Seed, die Facecam-Bilder zusätzlich einen Encoder-Thread. Ein eigener Fall prüft, dass die Lücke unter der Kamera nicht geschluckt wird.

Die jüngeren Betriebshandbücher in diesem Repo sind Deutsch (`HETZNER.md`, `docs/OPERATIONS.md`). README, `GAMING.md` und `DEPLOY.md` sind Englisch. Diese Bestandsaufnahme ist deshalb Deutsch.

## Kurzfazit

PeakCut ist ein funktionsfähiger, selbst gehosteter Clip-Studio mit Dashboard, Warteschlange, Sprache-zu-Text, Untertiteln und Posting-Anbindung. Der Fork hat daraus zusätzlich eine Gaming-Watchlist, Live-Aufnahme, Facecam-Erkennung, Discord-Webhooks, Buffer-Entwürfe und ein enges Ressourcenprofil für einen kleinen Hetzner-Server gemacht. Die automatisierten Tests dazu sind umfangreich und auf diesem Commit grün.

Der geschlossene Weg ist synthetisch nachgewiesen: ein lokal erzeugter Stream läuft durch Erkennung, Auswahl, 9:16-Render, Untertitel, Buffer-Entwurf und Discord-Hinweis, und die Aufbewahrung greift am fertigen Clip. Der erlaubte Kurztest an einem echten Stream, wie `docs/OPERATIONS.md` ihn beschreibt, bleibt offen. Die Watchlist nimmt auf dem kleinen Profil standardmäßig zwei Streams auf, sucht Momente über Lautstärke, Chat und höchstens sechs Bildaufrufe pro Streamstunde. Dieselben Kanäle werden auch auf neue Uploads und abgeschlossene Sendungen geprüft. Der erste Blick merkt sich nur, was schon da ist. Danach geht jedes neue Video einmal durch den vorhandenen Videoweg und endet, wenn die Prüfung besteht, als Buffer-Entwurf. Live-Aufnahmen behalten Platz, Platte und Prozessor. Der Gaming-Pfad behält das Live-Transkript nicht und liefert TikTok-Entwürfe zur manuellen Prüfung. „clip that“, „clip it“ und die Trigger-Wörter öffnen dabei wieder einen Clip, ohne die erkannten Wörter zu speichern. YouTube- und Kick-Chat kommen aus der öffentlichen Seitenquelle und fallen bei einem Fehler auf Lautstärke zurück. Eine Veröffentlichung ohne Menschen ist nicht umgesetzt. Pull Request [#9](https://github.com/drerie222/peakcut/pull/9) hat die ruhigen Momente begonnen und ist nicht gemergt; `76438cb` ersetzt ihn.

## Herkunft und Umfang

| | |
|---|---|
| Dieses Repo | [drerie222/peakcut](https://github.com/drerie222/peakcut), öffentlicher Fork |
| Upstream | [haziqahmedqasmi/PeakCut](https://github.com/haziqahmedqasmi/PeakCut), letzter Upstream-Push 26. November 2026 |
| Commits auf `main` | 42, vom 14. bis 19. November 2026 |
| Code | 42 Python-Module unter `studio/`, eine App-Seite `web/index.html` (2729 Zeilen), dazu Landing, Login, Admin, Rechtstexte |
| Issues | Im Fork aus (`has_issues: false`). Die Suche findet 0 Issues. Die Nummern in älteren Commit-Texten (`#19`, `#28` …) gehören zum Upstream-Tracker |
| Secrets im Git | Keine gefunden. `.env`, `secrets/` und `data/` stehen in `.gitignore` |

Die Gaming-, Hetzner-, Buffer- und Discord-Arbeit liegt in den Fork-Commits ab dem 18. November 2026. Die Update-Prüfung und der Stern-Button zeigen auf diesen Fork (`PEAKCUT_REPO`, Standard `drerie222/peakcut`). Der Follow-Button bleibt das Instagram des ursprünglichen Autors. Siehe M1.

## Behauptete Funktionen

„Funktioniert“ heißt hier: der Codepfad ist da und die Testsuite deckt ihn mit simulierten Plattformen, KI, Discord und Buffer ab. Ein Live-Nachweis auf Twitch, YouTube, Kick oder dem Hetzner-Server gehört nicht zu diesem Stand.

| Behauptung | Urteil | Woran das hängt |
|---|---|---|
| Läuft auf einem Hetzner-Server mit Ubuntu | Teilweise | Deploy-Profil ist da: `Dockerfile`, `docker-compose.yml`, `deploy/docker-compose.hetzner.yml`, `deploy/Caddyfile`, `HETZNER.md`, `docs/OPERATIONS.md`. Zielprofil: Ubuntu, 2 Shared vCPU, 4 GB RAM, 80 GB SSD, PostgreSQL 16, Caddy, Anmeldung an, Registrierung aus, nur Buffer-Entwürfe. Ob dieser Server gerade läuft, ist aus dem Repo nicht erkennbar und wurde hier nicht geprüft. `HETZNER.md` und `docs/OPERATIONS.md` sagen selbst, dass ein 24-Stunden-Lauf auf der echten Hardware und der öffentliche TLS-Handshake mit der eigenen Domain offen sind. |
| Web-Dashboard | Funktioniert | `web/index.html` ist die angemeldete App, ohne Build-Schritt. Routen und der Request-Gate sitzen in `studio/server.py`. Mit `PEAKCUT_ACCOUNTS=0` (Code-Standard) öffnet das Dashboard ohne Login, aber nur wenn der Server an `127.0.0.1`, `::1` oder `localhost` bindet. Eine andere Adresse bricht den Start ab (`M3`). Docker und das Hetzner-Profil setzen Anmeldung an. Unter 640 Pixeln werden Tabellen mit der Klasse `stack` als Karten gezeigt. Die Watchlist nutzt eine Spalte, die Post-Warteschlange zwei. Siehe `docs/MOBILE_WATCHLIST.md`. |
| Automatische Stream-Überwachung | Funktioniert, mit Lücken | `studio/live.py` `watch_loop` etwa alle 120 Sekunden, `studio/watchlist.py` `poll`, `studio/profiles.py` `live_shared` für YouTube, Twitch und Kick über öffentliche Seiten und yt-dlp. Neue Abfragen mindestens 2 Sekunden auseinander. Chat bei Twitch über IRC, bei YouTube und Kick über die öffentliche Seitenquelle (`studio/chatfeed.py`). Ein Fehler dort lässt die Aufnahme auf Lautstärke weiterlaufen. Dieselbe Runde prüft danach neue Uploads und VODs (`studio/vod.py`). |
| Streamer-Watchlist | Funktioniert | `studio/watchlist.py` `PRESET`: 30 feste Kanäle, Priorität A/B/C, Layout Full Gameplay, 25–90 Sekunden. Import über **Watchlist → Import 30 streamers** (`web/index.html`). Neue Einträge starten aus. Auswahl in `studio/selection.py`. |
| Automatische Aufnahme und Verarbeitung | Funktioniert, zwei Plätze | `studio/live.py` `Session`: ffmpeg kopiert den Stream in rollende `.ts`-Segmente, PCM nur für die Analyse. Schnitte über `studio/jobs.py` und `studio/render.py`. Kleines Profil und Hetzner: zwei Aufnahmen, ein Render-Worker, ein Job-Worker (`PEAKCUT_LOW_RESOURCE` ist im Code standardmäßig `1`). |
| Facecam-Erkennung | Funktioniert als Heuristik | `studio/facecam.py`: stehende Kanten plus ruhiges Bildinneres, optional ein JPEG an die eingestellte KI. Getestet mit synthetischem Bild (`tests/test_facecam.py`). Kein Gesichtserkennungsmodell. Unsichere Funde werden verworfen. |
| Discord-Webhooks | Funktioniert, wenn konfiguriert | `studio/discord_clips.py`. Drei URLs: `DISCORD_CLIPS_WEBHOOK_URL`, `DISCORD_LIVE_WEBHOOK_URL`, `DISCORD_STATUS_WEBHOOK_URL`. Leer heißt aus. Versand im Hintergrund, ein Eintrag pro Clip, höchstens drei Versuche. Nur HTTPS auf `discord.com`. |
| Buffer-Integration für TikTok-Entwürfe | Funktioniert bis zum Entwurf | `studio/buffer.py`, GraphQL an `api.buffer.com`, `saveToDraft: true`. Kein automatisches Veröffentlichen. Hetzner setzt `PEAKCUT_DRAFT_ONLY=1`. Watchlist-Clips laufen über `studio/watchlist.py` `export_round`, nach Qualitätsprüfung. Der Videolink `/pub/buffer/` ist ohne Login abrufbar, aber nur für diese gerenderte Version, höchstens 24 Stunden (`PEAKCUT_BUFFER_LINK_HOURS`), und er endet beim Widerruf, beim Löschen oder Neutrendern und wenn eine Statusprüfung den Entwurf als veröffentlicht sieht (`M2`). |
| Ressourcenprofil für den kleinen Server | Umgesetzt, Aufnahme synthetisch gemessen | `studio/load.py` bremst bei CPU, freiem RAM und Platte. Hetzner-Limits: App 1,5 vCPU / 2816 MiB, DB 0,3 / 384 MiB, Caddy 0,15 / 96 MiB, 12 GB harte Reserve, zweite Aufnahme pausiert unter 16 GB frei, Rohdateien 168 Stunden, fertige Clips 14 Tage, Prüfung und Entwürfe 30 Tage, Ordnerbudget 40 GB, Ausgabe 24 fps, ein ASR-Thread, ein Encoder-Thread. Die Messung von zwei Stream-Kopien plus einem Render steht in `HETZNER.md`. Sie lief auf zwei CPUs mit synthetischem Material, nicht auf dem Hetzner-Host. |
| Umfangreiche Tests | Funktioniert | `tests/run.py`. Auf `503c5f6`: 28 Gruppen, 698 bestanden. Nach #11: 29 Gruppen, 737. Mit den ruhigen Bildfenstern: 30 Gruppen, 765. Mit Aufbewahrung und zwei Plätzen: 30 Gruppen, 788. Mit den Trigger-Wörtern: 31 Gruppen, 835. Mit dem behaltenen Live-Mix: 32 Gruppen, 846. Mit der Stimme: 33 Gruppen, 862. Mit der klareren Kodierung: 34 Gruppen, 878. Mit M2–M4: 34 Gruppen, 913. Nach der Warteliste: 37 Gruppen, 977. Mit YouTube- und Kick-Chat: 38 Gruppen, 1089. Mit neuen Videos und VODs: 39 Gruppen, 1146. Mit der Startprüfung: 40 Gruppen, 1229. Mit dem synthetischen Gesamtweg darauf: 41 Gruppen, 1261. Nach der Härtung vom 10. Dezember 2026: 41 Gruppen, 1274 bestanden, 0 fehlgeschlagen. Nach der Facecam-Korrektur vom 11. Dezember 2026: 41 Gruppen, 1278 bestanden, 0 fehlgeschlagen, auf ffmpeg 6.1 und auf ffmpeg 7.1. Details unten. |

## Fokus

### Virale Momente

Heute gibt es keine eigene Viralitäts- oder Spielmodell-Bewertung. Die Signale sind:

| Signal | Stand | Ort |
|---|---|---|
| Lautstärke | Aktiv, alle Plattformen. RMS in dB pro Sekunde. Ein Sprung ist die Creator-Einstellung `auto_jump_pct` über dem Mittel der letzten drei Minuten (Standard 60, Grenzen 20 bis 300) und mindestens ein fester Pegel (`cur >= 0.035`). Fehlt die Zahl, bleibt `JUMP = 0.6`. | `studio/live.py` `_watch_spikes`, `studio/media.py` `loudness_per_second`, `studio/brain.py` `loud_zscore` |
| Twitch-Chat | Aktiv, anonym über IRC `justinfan` auf Port 6697. Gezählt werden Personen, wenn die Namen lesbar sind, sonst Nachrichten. | `studio/live.py` `_chat`, `_note_chat`, `_watch_spikes` |
| YouTube-Chat | Aktiv, ohne Schlüssel. Die öffentliche Live-Chat-Seite liefert eine Continuation, danach fragt `youtubei/v1/live_chat/get_live_chat` im Takt, den die Antwort nennt (mindestens 5, höchstens 30 Sekunden). Gezählt wird die Kanal-Id, nicht der Anzeigename. Nachrichtentext wird verworfen. `PEAKCUT_YOUTUBE_CHAT=0` schaltet es aus. Standard ist an. | `studio/chatfeed.py` `run_youtube`, `studio/live.py` `_note_chat` |
| Kick-Chat | Aktiv, ohne Schlüssel. Kanal-JSON liefert die Chatroom-Id. Seit Oktober 2026 ist der alte Pusher-Schlüssel tot; gelesen wird das Gast-Websocket, das kick.com selbst aushandelt (Centrifugo auf `*.platform.kick.com`). Gezählt wird die Absender-Id. `PEAKCUT_KICK_CHAT=0` schaltet es aus. Standard ist an. | `studio/chatfeed.py` `run_kick`, `studio/live.py` `_note_chat` |
| Zuschauerzahl | Wird bei Twitch, Kick und YouTube gelesen und in der Watchlist gespeichert. Der Bonus ist gedeckelt auf 12 Punkte und schlägt keine Prioritätsstufe. | `studio/profiles.py` `live_now`; `studio/watchlist.py` `_observation`; `studio/selection.py` `viewer_points` |
| Twitch-Clips, Marker, Helix | Fehlt | Manuell die Wörter „clip it/that“ und die Trigger-Wörter des Creators. Auf Gaming- und Watchlist-Streams hört das lokale Sprachmodell mit (`PEAKCUT_GAMING_TRIGGERS`, Standard an) und verwirft die Wörter danach. `0` schaltet das ab. |
| KI-Score | Aktiv, wenn ein Key gesetzt ist. VOD: Fenster über das Transkript, Score 0–100. Live-Talk: zwei getrennte Richter (Wörter, dann Lautstärke/Chat). Gaming-Live: Bildstreifen nach einem Sprung, und zusätzlich ruhige Fenster, Schwelle `min_score` (Creator-Standard 80, Launch-Beispiel in `GAMING.md` 65). | `studio/brain.py`, `studio/candidates.py` |
| Ruhige Szenen | Aktiv für erkanntes Gameplay, die Watchlist und Watch-Aufnahmen. Etwa alle 90 Sekunden ein lokaler Blick auf das letzte Fenster. Ein stilles Bild (Menü, Standbild) verbraucht keinen KI-Aufruf. Ein bewegtes Bild wird höchstens alle 600 Sekunden und höchstens 6-mal pro rollender Streamstunde an dieselbe KI geschickt, Wiederholungen inklusive (`PEAKCUT_QUIET_REVIEW_INTERVAL`, `PEAKCUT_QUIET_REVIEWS_PER_HOUR`). 0 schaltet die Extra-Aufrufe aus. Ist das Kontingent voll oder antwortet der Dienst erst nach mehr als zwei Minuten, wird das Fenster verworfen, die Aufnahme läuft weiter. Der Schnitt muss auf einem der fünf Bilder liegen. Es gibt kein Transkript und keinen Sprecher-Satz. Der Hook ist eine feste Bezeichnung. | `studio/live.py` `_consider_quiet`, `studio/brain.py` `judge_quiet`, `studio/candidates.py` |
| Bild und Bewegung | Stichprobe, kein Dauerblick. Facecam einmal pro Video. Ad-Pausen über `studio/quality.py` `static_ranges`, nur wenn `PEAKCUT_SKIP_STATIC=1`. Der ruhige Blick oben ist dieselbe Art Stichprobe, nur ohne Ton- oder Chat-Sprung. | `studio/facecam.py`, `studio/quality.py`, `studio/jobs.py` |
| Spielkontext | 24 Spiele als Textliste, darunter GTA VI. Tags und ein Zusatz im Prompt. Kein Wissen über Missionen, Kills oder die Karte. | `studio/games.py` `GAMES` |

Watchlist-Punkte (`studio/selection.py`): Priorität A/B/C = 30/15/0, Zuschauer höchstens +12, bestätigte GTA-VI-Kategorie +30, nur Titel +10, Warten bis +60, Abzug für bereits aufgenommene Minuten und fertige Clips. Ab drei Stunden Wartezeit kommt der älteste Kandidat vor dem höheren Punktwert. Wechsel des schwächsten Platzes: mindestens 20 Minuten Aufnahme, 10 Minuten Pause, nach 60 Minuten oder bei 25 Punkten Vorsprung über zwei Prüfungen.

Im Gaming-Pfad (`studio/live.py` `_transcribe_step`) wird das gemischte Audio nicht als Streamer-Text behalten, sobald ein Spiel, die Watchlist oder ein geschütztes Layout erkannt ist. Der gerenderte Clip spielt dieses Audio trotzdem. `PEAKCUT_GAMING_TRIGGERS` (Standard an) lässt dasselbe Audio vorher durch das eine lokale Sprachmodell laufen. „clip that“, „clip it“ und die Trigger-Wörter des Creators öffnen einen Clip um diesen Moment, mit leerem Hook und ohne Untertitel aus diesem Ton. Die Wörter landen nicht in `words.json`, nicht in der Live-Karte und nicht im Zitat. Ist die eine Modellkopie belegt, wird keine zweite gestartet. Liegt mehr als etwa 24 Sekunden Audio an, wird der ältere Rest übersprungen, damit die Aufnahme nicht wegen des Rückstands stoppt. Dieselbe Pause von 45 Sekunden und höchstens drei wartende Clips verhindern eine Serie aus einem Ruf. `0` verwirft das Audio wieder ungehört. Highlights kommen weiter aus Lautstärke, Chat (Twitch, und bei YouTube und Kick die öffentliche Seitenquelle) und einer Bildprüfung. Fällt der Chat aus, bleibt es bei Lautstärke und der Bildprüfung. Ohne KI-Key entfällt die Bildprüfung; ein reiner Lautstärkefund bleibt unter der Qualitätsgrenze für Buffer (`studio/quality.py` `gameplay_issue`). Ein Clip nur aus einem Trigger hat den Score 0 und wird nicht automatisch veröffentlicht.

`ai_only_on_spike` schiebt die planmäßige Wort-Frage auf bis zu 10 Minuten (`QUIET_MAX = 600`). Im Gaming-Pfad gibt es diese Wort-Frage ohnehin nicht. Ruhige Stellen ohne Sprung gehen über die Bildfenster oben, nicht über die Wort-Richter. Ein stilles oder übersehenes Stück zwischen zwei Fenstern bleibt unsichtbar. Pull Request [#9](https://github.com/drerie222/peakcut/pull/9) wollte dasselbe Loch schließen, zählt die Extra-Aufrufe aber zusammen mit Sprung, Facecam und Talk, und lässt ein volles Kontingent bis zu einer Stunde liegen. Der ist nicht gemergt.

Tote oder unbenutzte Stellen: `Session._chat_spike` ist entfernt. `auto_jump_pct` steuert die Sprung-Schwelle und steht im Creator-Setup. `brain.find_live_clips` ist entfernt. Die Funktion hatte keinen Aufrufer und hätte das Transkript an die KI geschickt.

### Videoqualität

| | Ist-Zustand |
|---|---|
| Ausgabe | 1080×1920. Standard 30 fps, Hetzner-Profil 24 fps (`PEAKCUT_OUT_FPS`). |
| Bild | `libx264`, CRF 21, yuv420p. Gewöhnlich Preset `veryfast`. Hat die Maschine Luft, Preset `faster` (`PEAKCUT_QUALITY_SPARE`, Standard an; `0` stellt `veryfast` wieder her). Optional `h264_qsv` nur wenn `PEAKCUT_LOW_RESOURCE` aus ist und die Probe klappt. Kein NVENC, kein VAAPI. Die 24 fps im Hetzner-Profil bleiben. |
| Ton | AAC 160 kbit/s, 48 kHz. Gewöhnlich ein Durchgang `loudnorm=I=-14:TP=-1.5:LRA=11`. Dieselbe freie Maschine misst den Ton kurz und setzt dann eine feste Verstärkung. |
| Aufnahme | Bis 1080p60, Stream-Copy, bei Verbindungsfehlern runter bis 720p oder 480p. Die Analyse dekodiert extra nach 16 kHz mono. |
| Layouts | `full_gameplay` (Standard für erkanntes Gaming und die Watchlist), `gameplay` (unscharfer Rand plus Facecam), `blur`, `zoom`, `crop`. `studio/render.py` `choose_layout`. |
| Facecam im TikTok-Layout | Eigene Fläche über dem Spiel. Eine bereits eingebrannte Kamera bleibt im Spielbild zusätzlich sichtbar (`docs/FULL_GAMEPLAY_TIKTOK.md`). |
| Schnitt | Schwarzer Anfang wird gesucht. Clips in stehenden Stellen können verworfen werden. Gaming-Entwürfe brauchen sichtbare Bewegung und einen belegten Höhepunkt. |

Das ist ein brauchbarer CPU-Export, kein Hardware-Encoder und kein echtes Reframing der Aktion im Spiel. Die klarere Stufe ist der gemessene Schritt, nicht `medium`: auf dem synthetischen Bild etwa 0,6 dB näher am gefilterten Bild, und bei einem wechselnd lauten Ton etwa 0,9 LU näher an −14 LUFS. `medium` lag nur 0,07 dB über `faster` und brauchte etwa 140 MiB mehr. Luft heißt: `load.busy()` ist falsch, mindestens 1 GB Speicher ist frei (`PEAKCUT_QUALITY_MIN_FREE_RAM_GB`) und die Platte liegt über der harten Grenze. Wird es während der kurzen Lautheitsmessung eng, nimmt dieser Clip die gewöhnliche Stufe. Endet ein klarerer Clip bei vollem Prozessor, nimmt der nächste die gewöhnliche Stufe, ohne den laufenden Encode abzubrechen. Die Qualitätsbeispiele in `docs/examples/` sind synthetisch. Die Zahlen stehen in `HETZNER.md`.

### Untertitel

Untertitel gibt es, wortweise, eingebrannt.

- Engine: sherpa-onnx, Modell `sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8` lokal auf der CPU (`studio/transcribe.py`). Optional ein zweiter Rechner mit NVIDIA nur für die Erkennung (`studio/asr_worker.py`, `deploy/gpu/`).
- Stile: bounce, hype, clean. Schrift Anton, Archivo Black, Poppins. ASS-Datei, ffmpeg-Filter `ass` (`studio/render.py` `build_ass`).
- Andere Schriften als Latein: Hindi und Urdu werden nach Latein umgesetzt (`studio/roman.py`), sonstige nicht lateinische Wörter fallen weg, wenn sie nicht zeichnbar sind.
- Gaming und Watchlist: der fertige Clip spielt immer die erste Audiospur, den Live-Mix (`studio/render.py` `soundtrack_args`). Eine bestätigte Mikrofonspur (2–8) bleibt der sicherste Weg und ersetzt den Mix nicht. Ohne sie versucht `studio/voice.py` nur am fertigen Clip, die Stimme herauszulösen (Spleeter, MIT, etwa 40 MB) und mit einem gespeicherten Stimmabdruck zu vergleichen (WeSpeaker CAM++, Apache-2.0, etwa 28 MB). Der Abdruck kommt von der Mikrofonspur, von „clip that“ oder von zwei Mundbewegungen derselben Stimme in der Facecam. Eine andere Stimme, ein stilles Gesicht oder ein zu kurzes Stück bleibt ohne Sprecher-Untertitel. `PEAKCUT_AUDIBLE_CAPTIONS=1` brennt unentschiedene Wörter als schlichte Ton-Untertitel ein, nicht als Zitat und nicht als Hook. Standard ist aus. `PEAKCUT_VOICE=0` schaltet den Versuch ab. Liegt weniger als 1 GB frei, bleibt der Clip ohne diese Untertitel und mit Ton.
- YouTube-VODs können das Plattform-Transkript zum Finden der Stelle nutzen (`PEAKCUT_YT_TRANSCRIPT`). Für Gaming gilt das nicht als Sprecher-Nachweis.

Öffentliche Streams haben fast nie eine eigene Mikrofonspur. Untertitel gibt es dort erst, wenn ein Stimmabdruck dieses Kanals existiert und das Stück lang genug und deutlich genug ist. Kurze Rufe, zwei Stimmen gleichzeitig und ein Spielbett, das lauter ist als die Stimme, bleiben ohne Zeile. Das ist Absicht: der synthetische Abstand zwischen zwei klar verschiedenen Stimmen ist eng, und ähnlich klingende Menschen wurden nicht gemessen. Der Hook bleibt eine Bezeichnung, kein Zitat. Der Editor nennt den Grund.

### Automatisierung

Ablauf, wenn ein Watchlist-Kanal an ist und ein Key gesetzt ist:

1. Alle zwei Minuten Live-Status. Score aus Priorität, Zuschauern, Spiel, Wartezeit und bisheriger Arbeit wählt die nächsten Kanäle. Ein fehlgeschlagener Start darf dreimal pro Sendung, mit wachsender Pause. Ist jeder Platz belegt, kann ein deutlich stärkerer Kanal die schwächste Aufnahme ablösen. Dafür braucht es zwei Prüfungen, 20 Minuten Mindestaufnahme, 10 Minuten Pause und 25 Punkte Vorsprung.
2. Aufnahme, Lautstärke, Chat. Twitch über IRC, YouTube und Kick über die öffentliche Seitenquelle, dieselbe Sprung-Schwelle. Ein Fehler am Chat wird ein kurzer Code und ändert die Aufnahme nicht. Ein Sprung legt einen Kandidaten ab (Hardlinks, höchstens 16 offen, 30 Stunden).
3. Bild-KI bewertet den Streifen. Annahme hängt an `min_score`, Abstand und `live_per_hour` (Standard 4).
4. Render in der Live-Warteschlange, höchstens 4 wartende Live-Renders.
5. Discord, sobald ein Webhook gesetzt ist.
6. Buffer-Entwurf nur für einen Admin, mit `watch_buffer`, Key, Kanal-ID und bestandener Prüfung. Bis zu drei Versuche bei 429/503.

Wiederaufnahme nach Neustart: `studio/live.py` `recover`, `studio/jobs.py` `_pick_up_after_restart`. Ist die Platte unter der harten Reserve, räumt PeakCut einmal auf und startet dann keine neue Aufnahme und keinen neuen Render (`studio/load.py`, `studio/storage.py`). Unter der engeren Schwelle läuft nur noch eine Aufnahme. Auf dem kleinen Profil gelten 7 Tage für Rohdateien, 14 Tage für gewöhnliche fertige Clips und 30 Tage für Clips in Prüfung, mit offener Freigabe oder als Buffer-Entwurf. Ein voller Render-Platz überspringt den Moment, die Aufnahme läuft weiter. Was gelöscht wurde und wie voll die Platte ist, steht unter **Settings → Storage**, in der Admin-Übersicht und im Log.

Neu veröffentlichte Videos und VODs, wenn der Kanal eingeschaltet ist:

1. Dieselbe Runde, die den Live-Status prüft, fragt danach die letzten Einträge des Kanals ab. YouTube ist der öffentliche RSS-Feed. Eine Kanal-Id im Link reicht. Ein Handle wird mit `PEAKCUT_YOUTUBE_API_KEY` über die Data API aufgelöst, sonst steht die Id in der öffentlichen Kanalseite. Twitch nimmt Helix, wenn `PEAKCUT_TWITCH_CLIENT_ID` und `PEAKCUT_TWITCH_CLIENT_SECRET` beide gesetzt sind. Sonst, oder wenn Helix nicht antwortet, dieselbe öffentliche Web-Abfrage wie der Live-Check. Kick liest `https://kick.com/api/v2/channels/{name}/videos`. Ein Fehler wird ein kurzer Code (`http_403`, `format`, `timeout` und dieselbe Art Namen) und ändert die Live-Aufnahme nicht.
2. Der erste erfolgreiche Blick speichert die Ids, die schon da sind, und legt keinen Job an. Was danach neu in der Liste steht, wird einmal in `studio/jobs.py` gelegt, als normaler Video-Link des Creators. Die Id steht in `vod_seen.json` im Benutzerordner und am Job (`watch_vod`). Ein Neustart trägt Jobs, die schon existieren, wieder ein. Eine noch laufende Sendung wird nicht gespeichert, damit das spätere VOD nicht verloren geht. Eine Sendung, die schon als Live aufgenommen wurde, wird nicht noch einmal geladen.
3. Der Job sucht Highlights wie ein eingefügtes Gaming-Video: Lautstärke, und die KI, wenn ein Key da ist und der Weg sie ruft. Schnitt, 9:16 und Untertitel sind `studio/render.py` und `studio/speaker.py`. Watchlist-Layout bleibt Full Gameplay. Ein Score über 0 mit bestandener Prüfung wird ein Buffer-Entwurf, über denselben Weg wie ein Live-Clip (`studio/watchlist.py` `on_clip_ready`). Direkte Posts bleiben aus.
4. Die Verarbeitung startet nicht, solange eine Aufnahme läuft, ein live geschalteter Kanal noch einen Platz bekommen kann, die Platte an der Reserve oder im engen Bereich ist, das Ordnerbudget voll ist oder `load.busy()` wahr ist. Pro Runde wird höchstens ein neues Video angestellt. Läuft die Verarbeitung und ein Kanal geht live, darf die Aufnahme trotzdem starten, wenn dieses Video die einzige schwere Arbeit ist. Es hält an der nächsten Stelle an und wird später fortgesetzt. `PEAKCUT_VOD_WATCH=0` schaltet den Gang aus. `PEAKCUT_YOUTUBE_VOD`, `PEAKCUT_TWITCH_VOD` und `PEAKCUT_KICK_VOD` schalten je eine Quelle aus.

Die Seitenquelle bei YouTube ohne API-Key, die Twitch-Web-Abfrage ohne Helix-Zugang und die Kick-Videoliste sind kein dokumentierter Vertrag. Sie können sich ändern oder gesperrt werden. Das ist dieselbe Klasse Abruf wie der bisherige Live-Check, kein Opt-in des Kanals. Ob das gegen die Nutzungsbedingungen der Plattform steht, bleibt eine Betriebsfrage. Die Schalter oben sind der Opt-out. Ein Helix- oder YouTube-Schlüssel ist freiwillig. Fehlt er, oder lehnt der Dienst ihn ab, bleibt der öffentliche Weg, außer die Quelle ist abgeschaltet. Es wird kein Bezahldienst angelegt und nichts veröffentlicht.

Was nicht von allein läuft:

- Kanäle starten aus. Jemand muss sie einschalten und das Recht dazu haben.
- Videos, die beim ersten Blick schon online waren, werden nicht nachgeholt. Eine Pause, die länger dauert als das Fenster der letzten etwa 15 Einträge, kann ein Video verpassen, das aus der Liste gerutscht ist.
- Watchlist-Clips überspringen `studio/posting.py` `on_clip_ready`. YouTube, Instagram und TikTok direkt sind für diesen Pfad aus. Das Hetzner-Profil lässt direkte Posts gar nicht zu.
- Veröffentlichen in TikTok bleibt ein Schritt in Buffer.
- Ohne KI bleiben semantische Titel und die Bildfreigabe aus. Lautstärke allein reicht für den Entwurf nicht.
- Ein KI-Kontingent (HTTP 429) hält den Ausschnitt bis zu 30 Stunden für einen neuen Versuch. Es erzeugt keine zusätzliche Kapazität.

Die Liste **Wartet auf dich** im Dashboard sammelt, was eine Person entscheiden oder anstoßen muss: einen automatischen Clip, den die Unterhaltungs- oder Medienprüfung im Editor hält, einen zurückgehaltenen Buffer-Entwurf, einen Buffer-Entwurf zur Prüfung, einen fehlgeschlagenen Render oder Export, einen Aufnahme-Fehlercode, eine 429-Wartezeit und eine Platte nahe der Reserve. Grund und Sprung zum Clip oder Job stehen in derselben Zeile. **Retry** gibt es nur für einen fehlgeschlagenen Render, einen fehlgeschlagenen Buffer-Export und einen fehlgeschlagenen Highlight-Schritt mit noch vorhandenem Material. Freigeben oder Verwerfen eines gehaltenen Clips bleibt ein Schritt im Editor. Die Liste legt keinen Post an und keinen Buffer-Entwurf an, solange die Prüfung nicht besteht. Der Zähler steht in der Navigation und, auf dem Telefon, am Menü. Die Seite fragt nicht öfter: `/api/status` und `/api/sync` liefern Liste und Zahl mit, und eine unveränderte Sync-Antwort bleibt nur das Token.

### Server-Effizienz

Bewusst knapp für 4 GB: eine Modellkopie, ein Thread, ein Encoder-Thread, zwei Aufnahmen, eine Render-Spur, keine Container-Swap-Datei, Logs 10 MB × 3. `OPENBLAS_NUM_THREADS` und `OMP_NUM_THREADS` sind 1. Eine zweite Aufnahme ist Stream-Kopie und liegt in der Messung bei etwa 1 % eines Kerns und 53 MiB. Der Render bleibt der schwere Teil und läuft allein.

Die letzten Messungen in `HETZNER.md` und `docs/OPERATIONS.md` stammen aus einem Cloud-Container mit zwei CPUs, nicht vom Hetzner-Host: etwa 0,9–1,3 GiB RSS für Parakeet plus Render, Render gröber in der Größenordnung von einer halben bis einer Minute für eine knappe Minute Clip. Die Kodierstufen wurden hier erneut mit `tests/benchmark_small.py --quality` gemessen, auf zwei CPUs und mit 2816 MiB Adressraum je ffmpeg. Gemeinsames Container-RAM, Shared-CPU über Stunden und echte Plattformstreams sind dort als offen markiert.

30 gleichzeitige Aufnahmen passen nicht in dieses Profil. Zwei Plätze decken die stärksten Kanäle ab, der Rest wartet. Ein deutlich stärkerer Stream kann den schwächeren Platz übernehmen. Parallel virale Momente auf den übrigen Kanälen gehen verloren, bis ein Platz frei wird.

## Tests und Checks

Umgebung dieser Prüfung: Python 3.12.3, ffmpeg 6.1.1, Abhängigkeiten aus `requirements.txt`. `python -m compileall -q studio tests` endete mit Code 0. Es gibt kein Ruff, Flake8, Mypy oder Coverage-Setup. Eine Abdeckungszahl existiert deshalb nicht.

`python tests/run.py` endete auf `503c5f6` mit Code 0, 698 bestandene Prüfungen in 28 Gruppen. Der Runner zählt Zeilen, die mit `PASS` beginnen. Übersprungene Prüfungen kennt er nicht; im Protokoll stand keine. Pull Request #11: 737 bestanden, 29 Gruppen. Mit den ruhigen Bildfenstern: 765, 30 Gruppen. Mit Aufbewahrung und zwei Plätzen: 788, 30 Gruppen. Mit den Trigger-Wörtern: 835, 31 Gruppen. Mit dem behaltenen Live-Mix: 846, 32 Gruppen. Mit der Stimme gegen Spieldialog: 862, 33 Gruppen. Mit der klareren Kodierung: 878, 34 Gruppen. Mit M2–M4: 913, 34 Gruppen. Nach den Twitch-Fehlercodes, der Unterhaltungsbewertung und der Liste „Wartet auf dich“: 977, 37 Gruppen. Mit dem öffentlichen YouTube- und Kick-Chat: 1089, 38 Gruppen. Mit neuen Uploads und VODs: 1146, 39 Gruppen. Mit der Startprüfung und der Worktree-Version: 1229 bestanden, 0 fehlgeschlagen, 40 Gruppen. Die Startprüfung steht bei 78, die Warteliste bei 29 und die Update-Prüfung bei 46. Dieser Stand, Python 3.12.3 und ffmpeg 6.1.1, lokal am 9. Dezember 2026, nach dem synthetischen Gesamtweg darauf: 1261 bestanden, 0 fehlgeschlagen, 41 Gruppen. Am 10. Dezember 2026, nach der Härtung: 1274 bestanden, 0 fehlgeschlagen, 41 Gruppen. Am 11. Dezember 2026, nach der Facecam-Korrektur: 1278 bestanden, 0 fehlgeschlagen, 41 Gruppen, die Facecam-Gruppe bei 38. Dasselbe Ergebnis dreimal mit ffmpeg 6.1.1 und Python 3.12.3 und dreimal mit ffmpeg 7.1.5 und Python 3.13. Die Trigger-Gruppe steht bei 44, weil die Unterhaltungsbewertung ältere Fälle angepasst hat. Neu in der Tabelle sind der Live-Chat von YouTube und Kick (jetzt 117), „newly published videos and past broadcasts“ (jetzt 65), die Startprüfung mit 78 Prüfungen, und der Weg vom Stream zum Entwurf mit 32 Prüfungen. Die Chat-, VOD- und Startprüfungen öffnen keine Verbindung und laden kein echtes Video. GitHub Actions sind auf diesem Repo seit dem 3. Dezember 2026 nicht mehr gelaufen; die Zahl ist der lokale Lauf.

| Gruppe | Bestanden |
|---|---:|
| permissions | 56 |
| abuse and limits | 40 |
| queue under load | 12 |
| deleting and bulk actions | 17 |
| big uploads in pieces | 19 |
| AI services | 26 |
| no sign-in, and the AI key from the dashboard | 39 |
| Hindi and Urdu captions in Roman letters | 28 |
| turning captions off and back on | 16 |
| connecting YouTube, Instagram and TikTok | 38 |
| saving TikTok drafts in Buffer | 45 |
| Discord clip notifications | 33 |
| gaming watchlist and draft workflow | 34 |
| a live stream becomes one draft per moment | 32 |
| newly published videos and past broadcasts | 65 |
| gaming clip quality and speaker attribution | 21 |
| mixed gaming audio kept, captions withheld | 9 |
| streamer voice against game dialogue | 16 |
| spoken triggers on a gaming stream | 44 |
| full gameplay TikTok layout and rendering | 25 |
| clearer encode when the processor has room | 16 |
| 24x7 quotas, capture and recovery | 31 |
| Twitch capture reconnect and retained timeline | 19 |
| quiet gaming scenes | 28 |
| entertainment scoring, recovery and clip ratings | 20 |
| the waiting list | 29 |
| Hetzner scheduling, resource limits, retention and drafts | 54 |
| the install check | 78 |
| the new-version notice | 46 |
| a jump in loudness or chat | 17 |
| live chat on YouTube and Kick | 117 |
| no limits by default | 9 |
| captions never overlap, stuck clips, sentence endings | 20 |
| ad breaks and frozen screens | 8 |
| answers that are not quite right | 11 |
| knowing which game a stream is | 32 |
| finding the facecam in a gaming stream | 38 |
| fresh installs: ffmpeg, the speech model, AI errors | 17 |
| the storage folder: full drive, open, move | 20 |
| security: visitor address, email addresses, Google sign-in, prompts | 44 |
| long logs, the machine monitor, failed recordings, admin day totals | 9 |
| **Summe** | **1278 bestanden, 0 fehlgeschlagen, 0 übersprungen** |

Die Gruppe „fresh installs“ hat das Sprachmodell einmal in den Wegwerf-Datenordner geladen und der Runner hat den Ordner danach gelöscht. Buffer, Discord, KI und Plattformen bleiben in der Suite simuliert. Medien sind synthetisch (ffmpeg-Testbilder), keine fremden Streams. Die Chat-Prüfungen öffnen keine Verbindung zu YouTube oder Kick.

Die Gruppe „a live stream becomes one draft per moment“ ist der geschlossene Weg. ffmpeg erzeugt lokal 150 Sekunden Bild mit Bewegung, eine stille Facecam oben links und zwei Tonspuren. Die Programmspur hat einen klaren Lautstärkesprung, danach kommt ein nachgebauter Chat-Burst von sechs Personen. Beides läuft durch den echten Aufnahme-Takt, `_watch_spikes`, die Highlight-Warteschlange, den 9:16-Render mit Facecam, die eingebrannten Mikrofon-Untertitel, den Buffer-Export und den Discord-Versand. Die Bildprüfung, Buffer und Discord antworten nur als Attrappe. Das Sprachmodell wird nicht geladen; die Trigger-Stelle hört mit und behält keine Wörter. Geprüft wird am fertigen Clip: 1080×1920, Dauer im Fenster 15–18 Sekunden, AAC 48 kHz, integrierte Lautheit nahe −14 LUFS (gemessen −13,78 und −14,05, True Peak −1,49 und −9,62 dBTP), der Schnitt liegt auf dem erkannten Moment, ein Entwurf pro Ereignis, der zweite Export legt keinen zweiten Entwurf an, `saveToDraft: true`, kein Direktpost, Rohschnitt nach der Frist weg, Entwurf bleibt, ein als veröffentlicht markierter Entwurf folgt der kürzeren Frist. Dieselbe Gruppe prüft, dass der VOD-Wächter während dieser Aufnahme keinen Download anlegt: die Liste ist nachgebaut, der Grund ist `recording`. Sechs Wiederholungen lagen bei etwa 29,5 Sekunden Wandzeit, 34 Sekunden CPU, 435 MiB RAM-Spitze im Prozessbaum und 274 MiB Datenordner. Im Lauf vom 9. Dezember 2026, zusammen mit dem VOD-Wächter und der Startprüfung, brauchte die Gruppe 30,1 s, 34,6 s CPU, 435 MiB RAM und 274,1 MiB Platte. `python tests/probelauf.py` ist derselbe Lauf und druckt die Zeile `PROBE`.

Dabei ist ein Integrationsfehler aufgefallen. Ein Sprung, der schon erkannt war, aber noch auf sein Nachfenster wartete, ging verloren, wenn der Stream genau zwischen der Prüfung und dem Schleifenende aufhörte. Der Abschluss wartet jetzt, bis aus dem Sprung ein Kandidat geworden ist oder er verworfen wurde. Ein Stopp von Hand behält einen noch nicht abgeschickten Sprung nicht.

Browser-Skripte aus `.github/workflows/tests.yml`, gegen lokales HTML mit gemockten Antworten, ohne Twitch, Buffer oder andere externe Dienste: `tests/test_twitch_player.cjs`, `tests/test_layout_editor.cjs`, `tests/test_waiting_list.cjs`, `tests/test_watchlist_mobile.cjs` und `tests/test_post_queue_mobile.cjs`. Das Twitch-Skript startet dabei `tests/test_chat_status.cjs` mit. Das Chat-Skript prüft die Live-Karte: der Fehlercode erscheint, der Nachrichtentext nicht, und ohne Fehlercode verschwindet der Hinweis. Am 9. Dezember 2026 lokal mit Playwright 1.56.1 erneut gelaufen, Chromium und WebKit. Watchlist und Post-Warteschlange laufen in Chromium und WebKit. Auf dem Telefon bleibt die Watchlist eine Karte mit einer Spalte und 44-Pixel-Zielen. Die Post-Warteschlange und jede andere `table.stack` wird darunter wieder zur Karte, ohne seitlichen Überlauf zwischen 320 und 430 Pixeln. Das Wartelisten-Skript prüft die Telefonbreite, die 44-px-Ziele, den Zähler und dass Retry nur den fehlgeschlagenen Render trifft.

Nebenbei im Protokoll, ohne Fehlschlag: eine Starlette-Warnung, dass `httpx` mit `TestClient` veraltet ist, und eine ncurses-Meldung von ffmpeg, weil die Suite in dieser Umgebung unter tmux lief. Die Discord-Zeile „ran out of attempts“ kommt aus dem Test, der erschöpfte Zustellversuche prüft (`studio/discord_clips.py`).

`HETZNER.md` und `docs/OPERATIONS.md` nennen keine feste Prüfungszahl mehr. Sie verweisen auf `python tests/run.py`, damit 623 und 642 nicht wieder als aktueller Stand gelesen werden. Die Messwerte zu Zeit und Speicher in `docs/OPERATIONS.md` bleiben die des damaligen Laufs.

Nicht Teil von `tests/run.py`: `tests/benchmark_small.py --quality` lief auf zwei CPUs mit synthetischem Bild und Ton. Die Zahlen stehen bei der Videoqualität und in `HETZNER.md`. Der Parakeet-Lauf dieses Skripts wurde hier nicht erneut ausgeführt. Die Stimmtrennung lief auf zwei CPUs (`taskset -c 0,1`). 15 Sekunden: 1,6 s, Spitze 621 MiB. 90 Sekunden am Stück: 3,9 s, Spitze 1778 MiB, deshalb in 15-Sekunden-Stücke geteilt: 4,7 s, Spitze 787 MiB. Dieselbe synthetische Stimme lag danach bei etwa 0,82–0,89, eine andere unter etwa 0,66, beide zugleich bei etwa 0,71. Ein Bett, das lauter ist als die Stimme, schob beide auf etwa 0,79 und bekommt keine Untertitel.

## GitHub, Pull Requests, CI

Workflow: `.github/workflows/tests.yml`, „PeakCut tests“, aktiv seit 19. November 2026. Jobs: Suite (Python 3.12, ffmpeg, `compileall`, `tests/run.py`) und Browser (Playwright 1.56.1, die Node-Skripte einschließlich der Live-Karte, „Wartet auf dich“, Watchlist und Post-Warteschlange zusätzlich in WebKit). Ubuntu 24.04.

| Lauf | Ergebnis | Worauf |
|---|---|---|
| [44560615144](https://github.com/drerie222/peakcut/actions/runs/44560615144) | erfolgreich | Push `main` `503c5f6`, 19. November 2026 |
| [44553867684](https://github.com/drerie222/peakcut/actions/runs/44553867684) | erfolgreich | PR #8 |
| [44550661496](https://github.com/drerie222/peakcut/actions/runs/44550661496) | erfolgreich | Push `main` nach PR #7 |
| [44543400318](https://github.com/drerie222/peakcut/actions/runs/44543400318) | erfolgreich | PR #7 |
| [44543089584](https://github.com/drerie222/peakcut/actions/runs/44543089584) | abgebrochen | älterer Lauf von PR #7, vom nächsten Lauf ersetzt |
| [44652650153](https://github.com/drerie222/peakcut/actions/runs/44652650153) | erfolgreich | offener PR #9 |

Commit `a920a91` hatte die GitHub-Tests einmal entfernt. Der Workflow oben ist seit PR #7 wieder da. Ältere `main`-Commits haben deshalb keine Actions-Läufe.

| PR | Stand | Inhalt |
|---|---|---|
| [#1](https://github.com/drerie222/peakcut/pull/1) | gemergt | CPU-Last und falsche Facecam-Funde |
| [#2](https://github.com/drerie222/peakcut/pull/2) | geschlossen am 28. November 2026, nicht gemergt | Discord-Clip-Nachrichten. Dieselbe Richtung ist auf `main` (Commit `34e8eb3` und spätere Live-/Status-Webhooks). Der Branch ist der Stand vom 18. November und bleibt hinter `main`. |
| [#3](https://github.com/drerie222/peakcut/pull/3) | gemergt | Buffer-Entwürfe |
| [#4](https://github.com/drerie222/peakcut/pull/4) | gemergt | Watchlist mit 30 Streamern |
| [#5](https://github.com/drerie222/peakcut/pull/5) | gemergt | Hetzner-Profil und faire Aufnahme-Wechsel |
| [#6](https://github.com/drerie222/peakcut/pull/6) | gemergt | Qualitätsprüfung und isolierte Streamersprache |
| [#7](https://github.com/drerie222/peakcut/pull/7) | gemergt | 24/7-Kontingente, Aufnahme, Wiederaufnahme |
| [#8](https://github.com/drerie222/peakcut/pull/8) | gemergt | Full Gameplay / TikTok als Standard |
| [#9](https://github.com/drerie222/peakcut/pull/9) | offen, nicht mergen | Ruhige Gaming-Highlights. Der Ansatz ist brauchbar, der Branch ist vor diesem Stand und hält Kandidaten bei vollem Kontingent bis zu einer Stunde. Ersetzt durch die ruhigen Bildfenster in diesem Baum. Schließen bleibt ein eigener Schritt und wird hier nicht ausgeführt. |
| [#10](https://github.com/drerie222/peakcut/pull/10) | gemergt | Diese Bestandsaufnahme: `docs/STATUS.md` und `docs/ROADMAP.md`. |
| [#11](https://github.com/drerie222/peakcut/pull/11) | gemergt (`d0a5884`) | Update-Prüfung und Stern-Button auf diesen Fork, `auto_jump_pct` angeschlossen, `_chat_spike` entfernt, Testzahlen ohne festen Zähler. |

## Schwächen

Schweregrade: hoch = verbiegt das Ziel oder kann Daten und Kosten treffen. Mittel = falsches Verhalten oder Betrieb, den man umgehen kann. Niedrig = Pflege, Warnung, toter Code.

| ID | Schwere | Befund |
|---|---|---|
| H1 | hoch | Die Moment-Suche ist kein reiner Sprungdetektor mehr, aber die ruhigen Fenster sehen nur einen Ausschnitt: höchstens sechs Bildaufrufe pro Streamstunde, ein Fenster von etwa 75 Sekunden. YouTube und Kick haben jetzt einen Chat, aber nur über die inoffizielle Seitenquelle. Antwortet sie nicht, gilt wieder nur Lautstärke plus diese Fenster; der Code steht im Log und auf der Live-Karte (`youtube_timeout`, `kick_http_403`, `youtube_format`, `kick_missing` und dieselbe Art Namen). Die Zuschauerzahl fließt gedeckelt in die Platzwahl ein und löst die Priorität nicht ab. |
| H2 | mittel | Zwei Aufnahmeplätze decken 30 Kanäle nicht parallel ab. Die Platte räumt gewöhnliche Clips nach 14 Tagen und Entwürfe nach 30 Tagen ab und hält das Datenverzeichnis unter 40 GB. Unbearbeitete Entwürfe bleiben bis zu dieser längeren Frist. Drei und mehr gleichzeitige Aufnahmen sind nicht gemessen und nicht der Standard. |
| H3 | mittel | Gemischter Gaming-Ton bleibt die Tonspur. Sprecher-Untertitel gibt es nur für Stücke, die zum gespeicherten Stimmabdruck passen (Schwelle 0.82, mindestens etwa 2 Sekunden) und deren Facecam-Mund, falls eine Facecam da ist, sich mitbewegt. Eine abweichende Stimme (im Syntheseversuch unter etwa 0.66) wird verworfen. Zwei Stimmen gleichzeitig lagen bei etwa 0.71 und bleiben draußen. Ein sehr lautes Spielbett drückt beide Stimmen auf etwa 0.79; dann gibt es keine Untertitel. Das ist an flite-Stimmen gemessen, nicht an echten Streamern. `PEAKCUT_AUDIBLE_CAPTIONS` ist standardmäßig aus. |
| H4 | hoch | Der Weg endet beim Menschen: Buffer-Entwurf, Qualitäts-Sperre, ausgeschaltetes Autopost für Watchlist-Clips. Das schützt vor ungeprüften Posts. Es ist kein autonomer Publisher. Ein KI-Tageslimit kann die Bildfreigabe stundenlang anhalten. |
| H5 | mittel | Neue Uploads und VODs warten, solange eine Live-Aufnahme läuft oder ein eingeschalteter Kanal noch aufgenommen werden kann. Bei vielen gleichzeitig live geschalteten Kanälen bleibt dieser Gang lange stehen. Pro Runde wird ein Video angestellt. Der erste Blick holt alte Videos nicht nach, und die Liste umfasst nur die letzten etwa 15 Einträge. YouTube ohne Schlüssel, Twitch ohne Helix und Kick sind kein dokumentierter Vertrag (`PEAKCUT_YOUTUBE_VOD`, `PEAKCUT_TWITCH_VOD`, `PEAKCUT_KICK_VOD`, oder `PEAKCUT_VOD_WATCH=0` für alles). |
| M1 | behoben | Update-Prüfung und Stern-Button zeigen auf `drerie222/peakcut`. Die eine Einstellung ist `PEAKCUT_REPO` in `studio/config.py`. `PEAKCUT_UPDATE_REPO` und `PEAKCUT_REPO_URL` gelten nur, wenn `PEAKCUT_REPO` leer ist. Der Follow-Button bleibt `https://www.instagram.com/haziq.builds/`, weil kein eigener Kanal feststeht. |
| M2 | behoben | `/pub/buffer/{token}.mp4` bleibt ohne Login abrufbar, das Token ist lang und nur als Hash gespeichert. Der Link gilt standardmäßig 24 Stunden (`PEAKCUT_BUFFER_LINK_HOURS`, mindestens 1, höchstens 168). Er endet früher über **Revoke Buffer video link**, beim Löschen des Clips oder des Videos, beim Neutrendern (die Version passt nicht mehr, der Hash wird gelöscht) und wenn **Check publication status** `sending` oder `sent` sieht. Ein Entwurf, der nur geplant ist (`scheduled`), behält den Link, weil Buffer die Datei noch brauchen kann. Eine Datenbank von vor dieser Änderung bekommt die Spalte beim Start; bestehende Links erhalten eine Lebensdauer ab diesem Start, nicht ein unbegrenztes Weiterleben. |
| M3 | behoben | `PEAKCUT_ACCOUNTS` bleibt im Code `0`, und das Image lauscht weiter auf `0.0.0.0`, damit Caddy es im Docker-Netz erreicht. Ist die Anmeldung aus und die Bind-Adresse keine Loopback-Adresse, bricht `python -m studio.server` mit Exit-Code 1 ab. Läuft der Prozess trotzdem, antwortet jede Anfrage mit 403. `PEAKCUT_ALLOW_OPEN_BIND=1` ist der benannte Opt-out und wird beim Start laut gesagt. `127.0.0.1`, `::1` und `localhost` bleiben ohne Anmeldung so einfach wie bisher. Compose setzt die Anmeldung weiter auf 1, das Hetzner-Profil ebenfalls. |
| M4 | behoben | `PEAKCUT_TRUST_PROXY` zählt nur bei genau `1`. Uvicorn übernimmt weitergeleitete Adressen nicht mehr (`proxy_headers` aus, kein `forwarded_allow_ips="*"`). `X-Forwarded-For` gilt nur, wenn die TCP-Verbindung von einem Proxy in `PEAKCUT_TRUSTED_PROXIES` kommt. Ist die Liste leer oder nicht gesetzt, zählen `127.0.0.1` und `::1`. Das Image setzt zusätzlich die privaten Netze (`10/8`, `172.16/12`, `192.168/16`, `fc00::/7`). Eine Adresse, die nur über so ein Netz trifft und das Default-Gateway dieser Maschine ist, zählt nicht: darüber kommt ein veröffentlichter Docker-Port an. Caddy im selben Compose-Netz ist kein Gateway und bleibt vertrauenswürdig, ohne Änderung an Caddyfile oder Compose. Ein Proxy auf dem Host, der durch den veröffentlichten Port geht, sieht aus wie dieses Gateway. Ihn nennt man in `PEAKCUT_TRUSTED_PROXIES`, und nur weil Compose den Port an `127.0.0.1` bindet. Ein Wert, der keine IP-Adresse ist, wird verworfen. |
| M5 | behoben | `brain.find_live_clips` ist entfernt. `_chat_spike` ist entfernt, `auto_jump_pct` steuert `_watch_spikes`, `GAMING.md` nennt den laufenden Wächter, und die Handbücher nennen keine feste Testzahl mehr. |
| M6 | behoben | Hat die Maschine Luft, kodiert PeakCut mit `faster` und zwei Lautheitsdurchgängen. Sonst bleibt `veryfast`, CRF 21, ein Durchgang. Die 24 fps im Hetzner-Profil sind unverändert. Hardware-Encoding bleibt ein eigener Punkt, weil das kleine Profil keine GPU hat. |
| N1 | niedrig | Keine Shell-Injection gefunden: ffmpeg, ffprobe und yt-dlp laufen mit Argumentlisten, ohne `shell=True`. Download-URLs müssen Hosts aus `PEAKCUT_ALLOWED_SITES` sein (YouTube, Twitch, Kick). Job- und Dateinamen sind eng geprüft. |
| N2 | niedrig | Prompt-Text aus Videos geht durch `brain._safe` (Steuerzeichen, Länge, `<`). Das ist eine Begrenzung, kein vollständiger Schutz vor einem bösartigen Transkript. |
| N3 | behoben | PR #2 ist am 28. November 2026 geschlossen und nicht gemergt. Die Discord-Funktion liegt auf `main`. Der alte Branch kann nicht mehr in den neueren Stand gemergt werden. |
| N4 | niedrig | Dependabot-Updates sind auf dem Fork aus. Die Abhängigkeiten sind fest gepinnt (`requirements.txt`), werden aber nicht automatisch auf Sicherheitsstände geprüft. |
| N5 | niedrig | Die Watchlist enthält große, fremde Kanäle. Der Code prüft keine Rechte. Einschalten ist ein manueller Schritt, und `README.md` legt die Rechte beim Betreiber ab. Ein eingeschalteter Kanal ohne Recht ist ein Betriebs- und Rechtsrisiko, kein geheimer Downloader. |
| N6 | niedrig | Ein bekannter Buffer-Link kann so schnell geladen werden, wie das Netz hergibt. Ein enges Limit pro Adresse könnte die Bereichsabfragen von Buffer abbrechen. Das Token ist nicht erratbar und läuft ab (`M2`). Deshalb bleibt es ohne Extra-Limit. Die übrigen öffentlichen Routen wurden mitgesehen: `/pub/{token}.mp4` für Direktposts ist signiert und eine Stunde gültig. `/media/` braucht eine Sitzung. Vorschau-Links bleiben auf YouTube, Twitch und Kick beschränkt. Dateinamen in Medien und Marken sind eng geprüft. `PEAKCUT_TRUST_PROXY=0` galt vorher als an, weil jede nicht leere Zeichenkette wahr war; das ist mit M4 behoben. |

Keine Schlüssel, Webhook-URLs, Passwörter oder Server-Adressen im Git. Die Domain-Beispiele in den Handbüchern sind Platzhalter (`clips.example.org`).

## Was dieser Stand nicht belegt

- Ob derselbe Weg auf einem echten Twitch-, YouTube- oder Kick-Stream sitzt. Der synthetische Gesamtweg ersetzt diesen Kurztest nicht.
- Ob der Hetzner-Server läuft, welches Commit dort liegt und wie voll Platte und RAM sind.
- Ob echte Twitch-, YouTube- oder Kick-Lives in der aktuellen yt-dlp-Version noch aufgehen.
- Ob der öffentliche YouTube- oder Kick-Chat an einem echten Live noch die Form hat, die `studio/chatfeed.py` erwartet. Die Tests füttern nachgebaute Seiten und Frames. Kick hat den alten Pusher-Schlüssel im Oktober 2026 abgeschaltet; der Leser folgt dem Gast-Websocket, das die Dokumentation der Watch-Seite zu dem Zeitpunkt beschreibt.
- Ob die Video-Listen von YouTube, Twitch und Kick an einem echten Kanal noch die Form haben, die `studio/vod.py` erwartet. Die Tests füttern nachgebaute Feeds. Es wurde kein echtes Video geladen und kein Aufruf mit echten Zugangsdaten gemacht.
- Ob Gemini auf echten GTA-Bildern brauchbare Schnitte wählt. Die Tests füttern festgelegte JSON-Antworten.
- Ob das eingestellte Modell auf echten ruhigen GTA-Bildern die festen Testdaten trifft. Die Suite schickt festgelegtes JSON, kein echtes Bild an einen Anbieter.
- Der Abstand zu Upstream über die Update-URL hinaus. Ein voller Abgleich der beiden `main`-Branches war nicht Teil dieser Prüfung.
