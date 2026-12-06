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
- Admin legt Eltern-Accounts an und kann Benutzername und Familienbeschreibung ändern. Unter „Meine Daten“ ändert jeder seinen Anzeigenamen, verwaltet seine Kinder (Namen ändern, hinzufügen, löschen), sein Passwort und sieht den Punkteverlauf inkl. Tauschpartner. Der Admin setzt Punktestände direkt auf einen absoluten Wert.
- Pro Kind und Tauschaktion: entweder Platz anbieten ODER Platz suchen (mit Gebot ab 0 Punkten).
- Ein Krippen-Platz kann von 1 Krippenkind oder 2 Kindergartenkindern genutzt werden, ein Kindergarten-Platz von 1 Kindergartenkind.
- Die benötigten freien Plätze werden aus der Zahl der Gesuche berechnet und sind für alle sichtbar.
- Rundenende: Standard jeweils 07:45 Uhr. Über das Zahnrad (Admin oder User mit Recht „Endzeit einstellen“) änderbar, automatisch oder manuell. Abschließen: Admin oder User mit Recht „Runden beenden“, oder automatisch zur Endzeit.
- Vergabe nach Gebot (höchstes zuerst). Bei Gleichstand gewinnt, wer zuerst geboten hat.
- Punkte: Wer erfolgreich einen Platz anbietet und abgibt, erhält 1 Punkt, unabhängig vom Gebot (Admin-Option: 2 Punkte, wenn ein Krippenplatz von zwei Kindergartenkindern genutzt wird). Der Käufer zahlt sein Gebot.
- Nach dem Abschluss gibt es eine kopierbare WhatsApp-Übersicht („Kind A von Familie B (Krippe/Kita) gibt den Platz ab an Kind C von Familie D (Krippe/Kita).“). Die Aktion wird archiviert (nur lesbar), und eine neue öffnet sich automatisch.
