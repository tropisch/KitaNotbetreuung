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
- Admin legt Eltern-Accounts an und kann Benutzername und Familienbeschreibung ändern. Unter „Meine Daten“ verwaltet jeder seine Kinder (Krippe oder Kindergarten), sein Passwort und sieht den Punkteverlauf.
- Pro Kind und Tauschaktion: entweder Platz anbieten ODER Platz suchen (mit Gebot ≥ 1 Punkt).
- Ein Krippen-Platz kann von 1 Krippenkind oder 2 Kindergartenkindern genutzt werden, ein Kindergarten-Platz von 1 Kindergartenkind.
- Die benötigten freien Plätze werden aus der Zahl der Gesuche berechnet und sind für alle sichtbar.
- Rundenende (Admin oder User mit Recht „Endzeit einstellen“): nur Uhrzeit, automatisch oder manuell. Abschließen: Admin oder User mit Recht „Runden beenden“, oder automatisch zur Endzeit.
- Vergabe nach Gebot (höchstes zuerst). Der Käufer zahlt sein Gebot. **Gleichstand:** Reichen die Plätze nicht für alle mit gleichem Gebot, erhält niemand von ihnen einen Platz (die umstrittenen Plätze bleiben frei). Reichen sie, bekommen alle einen Platz.
- Punkte für Anbieter (Admin-Einstellung): (a) alle eingesetzten Punkte gleichmäßig auf alle Anbieter, Rest je 1 Punkt an die frühesten Angebote; (b) immer 1 Punkt pro vergebenem Platz (optional 2 bei Krippenplatz für zwei Kindergartenkinder); (c) Gebot des Gewinners.
- Warnungen: weniger Angebote als Gesuche; Gleichstand bei Geboten.
- Danach wird die Aktion archiviert (nur lesbar), und eine neue öffnet sich automatisch.
