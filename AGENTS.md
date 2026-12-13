# Regeln für Agenten

## Git-Hosting: GitLab ist führend (seit 13.12.2026)

- Quelle ist **GitLab**: https://gitlab.com/Janez76/propus_spool (`git@gitlab.com:Janez76/propus_spool.git`). Branches, Merge Requests, Reviews, Merges und CI laufen nur dort. CI läuft auf dem eigenen Runner auf der NAS, nie auf GitLab-Runnern mit Minutenkosten.
- **GitHub** (github.com/Janez76/propus_spool) ist nur noch ein passiver Spiegel: nicht darauf pushen, keine Pull Requests, Issues oder GitHub Actions. Alles dort wird beim nächsten Abgleich von GitLab überschrieben.
- **Gitea** auf der NAS ist ein Backup-Spiegel, nur lesen.
- Gilt für alle KI-Werkzeuge und Agenten (Claude, Codex/ChatGPT, Cursor, Copilot, Gemini, Grok u. a.). Remote `origin` muss auf GitLab zeigen; zeigt er auf GitHub, zuerst umstellen.
