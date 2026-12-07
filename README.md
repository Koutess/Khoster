
# Khoster

A modern community platform for sharing downloads, files, links and posts.

Khoster is designed to provide a simple way for members to publish and discover downloadable content, with administrator moderation and flexible file storage.

## Features

### Community
- Invitation-only registration.
- Member profiles and upload history.
- Public browsing and downloads.
- Download posts, external links, announcements and text posts.
- Comments and notifications.
- Search, categories, tags and sorting.

### Downloads
- File descriptions and metadata.
- Cover images and screenshots.
- Multiple attachments per post.
- Upload progress and retry handling.
- Resumable multipart uploads.
- File integrity verification.
- Stable Khoster download pages.
- Configurable storage providers.

### Administration
- User and invitation management.
- Post approval, editing and rejection.
- Category management.
- Upload and storage monitoring.
- Statistics and audit logs.
- Application error monitoring.
- Backup and recovery tools.

## Technology

| Component | Technology |
|---|---|
| Frontend | React |
| Backend | FastAPI |
| Database | PostgreSQL |
| ORM | SQLAlchemy |
| Migrations | Alembic |
| Object storage | S3-compatible storage |
| Local storage | MinIO |
| Containers | Docker |
| Automation | GitHub Actions |
| Frontend hosting | GitHub Pages |

## Repository structure

```text
Khoster/
├── .github/
│   └── workflows/
├── frontend/
├── backend/
├── database/
│   └── migrations/
├── worker/
├── nginx/
├── tests/
├── docker-compose.yml
├── .env.example
├── .gitignore
└── README.md
```

## Local development

### Requirements

- Git
- Docker
- Docker Compose v2

Node.js and Python are also useful for development outside Docker.

### 1. Clone the repository

```bash
git clone YOUR_GITHUB_REPOSITORY_URL
cd Khoster
```

### 2. Configure the environment

Copy the example environment file:

Linux/macOS:

```bash
cp .env.example .env
```

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Replace all placeholder passwords and secrets in `.env`.

Never commit `.env` to GitHub.

### 3. Start Khoster

Once all application files and container configurations have been added:

```bash
docker compose up -d --build
```

### 4. Local development addresses

The planned local addresses are:

| Service | Address |
|---|---|
| Website | http://localhost:8080 |
| Backend API | http://localhost:8000 |
| API documentation | http://localhost:8000/docs |
| Health check | http://localhost:8000/health |
| MinIO console | http://localhost:9001 |

These addresses depend on the final service configuration.

## GitHub deployment

Khoster uses GitHub as its source-code repository and automation platform.

GitHub Actions will be configured to:

- Build the frontend.
- Run frontend checks.
- Run backend tests.
- Validate database migrations.
- Build Docker images.
- Publish images to GitHub Container Registry.
- Deploy the frontend to GitHub Pages.

### Frontend

GitHub Pages hosts the static React frontend.

The frontend connects to a separately hosted backend through its configured public API URL.

### Backend

FastAPI, PostgreSQL, the background worker and storage must run on separate hosting infrastructure or suitable managed services.

GitHub Pages cannot host these backend services.

## Storage

Khoster is designed around a provider-independent storage interface.

Potential providers include:

- Cloudflare R2.
- Amazon S3.
- MinIO.
- Supabase Storage.
- FuckingFast, subject to API access and successful integration testing.

The application should use provider-native multipart or resumable uploads where supported.

Khoster does not use custom 450 MB splitting.

Storage quotas and provider policies always apply.

## Community rules

- Registration requires an invitation.
- New posts require administrator approval.
- Administrators can edit, approve or reject pending posts.
- Members can delete their own published posts.
- Members cannot edit published posts.
- Downloads are publicly accessible.
- Comments are enabled.
- Roles are administrator and member.

The project does not include likes, bookmarks, reactions, report buttons, a Windows downloader or automatic 36-hour file expiry.

## Security

Production deployments should:

- Use HTTPS.
- Store secrets outside the repository.
- Hash passwords securely.
- Validate uploaded files.
- Keep storage credentials on the backend.
- Apply rate limits.
- Restrict administrator privileges.
- Keep uploaded files separate from executable website content.
- Back up database records and uploaded files.
- Test backup restoration.

## Project status

Khoster is under development.

The repository is being assembled file by file. Features described above are project goals and should not be considered implemented until their code and integrations have been added and tested.

A production release requires successful frontend builds, backend tests, database migration tests, storage integration tests and deployment verification.

## License

The project's license will be selected before public distribution.
