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
- Admin legt Eltern-Accounts an (Admin → Neuen User anlegen). Jeder User kann mehrere Kinder anlegen/löschen (Krippe oder Kindergarten).
- Pro Kind und Tauschaktion: entweder Platz anbieten ODER Platz suchen (mit Gebot ≥ 1 Punkt).
- Ein Krippen-Platz kann von 1 Krippenkind oder 2 Kindergartenkindern genutzt werden, ein Kindergarten-Platz von 1 Kindergartenkind.
- Beim Abschließen werden Gesuche nach Gebot vergeben (höchstes zuerst, bei Gleichstand früheres Gebot). Der Käufer zahlt sein Gebot. Der Anbieter erhält je nach Admin-Einstellung immer 1 Punkt (optional 2 bei einem von zwei Kindergartenkindern genutzten Krippenplatz) oder die Punkte des Gewinner-Gebots. Nicht vergebene Angebote geben keine Punkte.
- Danach wird die Aktion archiviert (nur lesbar), und eine neue öffnet sich automatisch.
