
# Khoster

A modern, dark-themed community platform for sharing downloads, files, links and posts.

## Features

Khoster is designed to include:

- Public browsing and downloads.
- Invitation-only member registration.
- Member profiles and upload history.
- Download posts, external links, announcements and text posts.
- File descriptions, covers, screenshots, tags and categories.
- Search, filtering and sorting.
- Admin approval before posts are published.
- Comments and notifications.
- Resumable multipart uploads.
- Multiple configurable storage providers.
- File integrity verification.
- Upload retry and recovery.
- Admin dashboard and moderation tools.
- Storage monitoring and migration.
- Audit logs and application error monitoring.
- Database backups and recovery.

## Technology

| Component | Technology |
|---|---|
| Frontend | React |
| Backend | FastAPI |
| Database | PostgreSQL |
| Object storage | S3-compatible storage |
| Local storage | MinIO |
| Deployment | Docker Compose |
| Automation | GitHub Actions |

## Repository structure

```text
Khoster/
├── .github/
│   └── workflows/
├── frontend/
├── backend/
├── database/
├── worker/
├── nginx/
├── tests/
├── docker-compose.yml
├── .env.example
├── .gitignore
└── README.md
```

## Requirements

For local development:

- Git
- Docker Desktop or Docker Engine
- Docker Compose v2

Node.js and Python are also useful when developing the frontend and backend outside Docker.

## Local setup

### 1. Clone the repository

```bash
git clone YOUR_GITHUB_REPOSITORY_URL
cd Khoster
```

### 2. Create the environment file

Copy the example configuration:

```bash
cp .env.example .env
```

On Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

### 3. Configure secrets

Open `.env` and replace all placeholder passwords and secrets.

Never commit `.env` to GitHub.

### 4. Launch Khoster

Once all application files and Dockerfiles have been added:

```bash
docker compose up -d --build
```

### 5. View the application

Local development addresses:

| Service | Address |
|---|---|
| Website | http://localhost:8080 |
| Backend API | http://localhost:8000 |
| API documentation | http://localhost:8000/docs |
| Health check | http://localhost:8000/health |
| MinIO console | http://localhost:9001 |

These addresses assume the local development configuration.

## GitHub deployment

Khoster uses GitHub for source control and automated builds.

GitHub Actions will be used to:

- Run frontend checks and builds.
- Run backend tests.
- Validate database migrations.
- Build Docker images.
- Publish Docker images to GitHub Container Registry.
- Deploy the frontend to GitHub Pages.

### Frontend hosting

GitHub Pages can host the built React frontend.

The backend must be hosted separately because GitHub Pages cannot run FastAPI, PostgreSQL or background workers.

Set the frontend API URL to the public backend address in the GitHub Actions environment.

### Backend hosting

The backend, database, worker and storage must run on suitable server infrastructure or managed services.

Keep API keys, database passwords and deployment credentials in environment variables or GitHub Actions secrets.

## Storage

Khoster is designed to support interchangeable storage providers.

The initial local development setup uses MinIO.

Additional provider integrations may include:

- Cloudflare R2.
- Amazon S3.
- Supabase Storage.
- FuckingFast, subject to API access and integration compatibility.

Provider limits, quotas and account policies still apply.

Large uploads should use the provider's supported multipart or resumable upload mechanism. Khoster does not use custom 450 MB file splitting.

## Security

Production installations should:

- Use HTTPS.
- Use strong, unique secrets.
- Keep private storage credentials on the backend.
- Restrict administrator privileges.
- Validate uploads.
- Keep uploaded files separate from executable website content.
- Apply login and API rate limits.
- Back up the database and uploaded files.
- Test backup restoration.
- Keep dependencies updated.

## Project rules

- Registration is invitation-only.
- New posts require administrator approval.
- Administrators can edit, approve or reject pending posts.
- Members can delete their own published posts.
- Members cannot edit published posts.
- Downloads are publicly accessible.
- Comments are enabled.
- There are no likes, bookmarks or reactions.
- There are no report buttons.
- There is no Windows downloader.
- There is no custom 450 MB splitting feature.
- Completed files do not have an automatic 36-hour expiry.

## Development status

Khoster is being assembled file by file in its GitHub repository.

The documentation and configuration files are being added before the application implementation.

Do not consider the application production-ready until the frontend, backend, database, storage integrations and automated tests have been implemented and verified.

## License

License and redistribution terms will be defined before public release.
