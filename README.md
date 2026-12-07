# Kita-Notbetreuung: Platztausch

Web-App, mit der Eltern bei Notbetreuung Betreuungsplätze gegen Punkte tauschen (Flask + SQLite, Docker).

## Installation auf dem Ionos-Server
1. Repo https://github.com/tropisch/KitaNotbetreuung hochladen (Dockerfile, requirements.txt und Ordner app/ im Hauptverzeichnis).
2. Auf dem Server (Docker + Docker Compose installiert) einen Ordner anlegen und dort `docker-compose.yml` sowie `.env` (Vorlage: `.env.example`) ablegen. In `.env` SECRET_KEY und ADMIN_PASSWORD setzen.
3. `docker compose up -d --build`
4. Aufruf: `http://SERVER-IP:8085`, Login mit ADMIN_USERNAME / ADMIN_PASSWORD.
   Die Datenbank wird automatisch im Volume `kita_data` angelegt (Backup: dieses Volume sichern).

Update: `docker compose up -d --build --no-cache`. Privates Repo: Git-URL mit Token nutzen oder per `git clone` + `build: .`.
Für HTTPS einen Reverse-Proxy (nginx/Caddy/Traefik) vor Port 8085 setzen. Das ist wegen der Passwörter dringend empfohlen.

## Spielregeln (wie umgesetzt)
- Admin legt Eltern-Accounts an und kann Benutzername und Familienbeschreibung ändern; Punktestände setzt er direkt auf einen absoluten Wert. Unter „Meine Daten“ ändert jeder seinen Anzeigenamen, verwaltet seine Kinder, sein Passwort und sieht den Punkteverlauf inkl. Tauschpartner.
- Pro Kind und Tauschaktion: entweder Platz anbieten ODER Platz suchen (Gebot ab 0 Punkten, Standard 1 Punkt).
- **Zwei Runden pro Tauschaktion.** Am Ende von Runde 1 (Uhrzeit oder manuell) werden passende Plätze fest vergeben. Offene Gesuche und nicht vergebene Angebote laufen in Runde 2 weiter. Nach Runde 2 wird die Tauschaktion archiviert und eine neue geöffnet. Standard-Endzeiten 07:00 und 07:45 Uhr (änderbar über das Zahnrad, oder per Umgebungsvariable DEFAULT_END_1 / DEFAULT_END_2). Automatisch oder manuell abschließen wählbar.
- Option „Krippenplatz an zwei Kindergartenkinder“: Ein = Krippenplatz an 1 Krippenkind oder 2 Kindergartenkinder, Kindergartenplatz an 1 Kindergartenkind. Aus = nur 1:1-Tausch, unabhängig von Krippe/Kindergarten. Die Punkte sind davon unabhängig.
- Gesuche: höchstes Gebot gewinnt, bei Gleichstand das früher abgegebene. Gibt es mehr Angebote als Gesuche, gibt zuerst ab, wer am wenigsten Punkte hat, danach wer zuerst angeboten hat.
- Punkte: Wer einen Platz bekommt, zahlt sein Gebot. Wer einen Platz abgibt, erhält immer genau 1 Punkt (auch bei 2 Kindern).
- Archiv: Der Admin kann Tauschaktionen löschen, die Punkte daraus werden rückgängig gemacht. Die Ergebnisseite zeigt, welche Plätze in welcher Runde vergeben wurden, plus kopierbarer WhatsApp-Text.
