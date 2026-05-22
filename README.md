# SecureTransfer

A secure message and file transfer web application built with FastAPI. It supports temporary sharing with 24-hour expiration and is designed to run seamlessly on Vercel's serverless environment.

## Features
- Send short text messages and/or files (up to 100MB).
- Generates a unique 4-character code (e.g. `SEC-A1B2`).
- Retrieves transfers securely using the code.
- Automatic expiration after 24 hours.
- Pluggable storage backend (Local Filesystem for dev, Vercel Blob for prod).

## Local Development

### Prerequisites
- Python 3.9+
- `pip`

### Setup

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

2. Run the application locally using Uvicorn:
   ```bash
   uvicorn main:app --reload
   ```

3. Open your browser and navigate to `http://localhost:8000`.

*Note: In local development, files are stored in the automatically created `data/`, `messages/`, and `uploads/` directories.*

## Vercel Deployment

Vercel's serverless functions have an ephemeral filesystem, meaning files saved locally will be lost. To handle this, the app uses **Vercel Blob Storage** in production.

### Step 1: Deploy to Vercel
1. Push this repository to GitHub/GitLab/Bitbucket.
2. Go to your [Vercel Dashboard](https://vercel.com/dashboard) and import the project.
3. Vercel will automatically use the provided `vercel.json` and `requirements.txt`.

### Step 2: Configure Vercel Blob Storage
1. In your Vercel project settings, navigate to the **Storage** tab.
2. Create a new **Vercel Blob** store and link it to your project.
3. This will automatically set the `BLOB_READ_WRITE_TOKEN` environment variable in your project.

### Step 3: Set Environment Variables
Go to your Vercel project **Settings > Environment Variables** and add:
- `STORAGE_BACKEND`: Set to `vercel_blob`

### Cleanup (Cron Job)
Vercel serverless functions do not continuously run background tasks. To clean up expired transfers from Blob Storage, you would ideally create a Vercel Cron Job that hits a specific endpoint, or the current implementation does lazy cleanup (deletes expired files when someone attempts to access them).

### Technical Notes
- **Static files:** Vercel serves the `static/` folder automatically based on the `vercel.json` routing configuration.
- **FastAPI adapter:** Vercel's Python runtime natively handles ASGI apps. Mangum is included for generic AWS Lambda/ASGI compatibility but is automatically handled by `@vercel/python`.
