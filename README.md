# SecureTransfer

A secure message and file transfer web app built with FastAPI. Supports multi-file uploads, dark/light mode, 24-hour auto-expiry, and is designed to run seamlessly on Vercel's serverless environment.

## Features
- 📤 Send short text messages and/or multiple files (up to 100MB total)
- 📦 Multiple files are automatically bundled into a ZIP
- 🔑 Generates a unique 3-character transfer code
- 📥 Recipients retrieve transfers using the code
- ⏱️ Automatic expiration after 24 hours
- 🌙 Dark / Light mode toggle
- 📱 Mobile-first responsive design
- ☁️ Vercel Blob Storage for persistent, serverless-safe storage

---

## Local Development

### Prerequisites
- Python 3.9+
- `pip`

### Setup

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

2. Run the application locally:
   ```bash
   uvicorn main:app --reload
   ```

3. Open your browser at `http://localhost:8000`

> **Note:** In local development, files are stored in `data/`, `messages/`, and `uploads/` directories.

---

## Vercel Deployment — Full Setup Guide

> ⚠️ **Important:** Vercel Serverless Functions have an **ephemeral filesystem** — any files written to disk are lost between function calls. You **MUST** use Vercel Blob Storage, or the receive page will always show "Transfer code not found."

### Step 1: Deploy to Vercel

1. Push this repository to GitHub.
2. Go to [Vercel Dashboard](https://vercel.com/dashboard) → **Add New Project** → Import your repo.
3. Vercel will auto-detect the `vercel.json` and `requirements.txt`.

### Step 2: Create Vercel Blob Storage

1. In your Vercel project dashboard, click the **Storage** tab.
2. Click **Create Database** → Choose **Blob**.
3. Give it a name (e.g., `securetransfer-blob`) and click **Create**.
4. Click **Connect to Project** and select your project.
5. This automatically sets the `BLOB_READ_WRITE_TOKEN` environment variable.

### Step 3: Set Environment Variables

Go to your Vercel project → **Settings** → **Environment Variables** and add:

| Variable | Value |
|---|---|
| `STORAGE_BACKEND` | `vercel_blob` |

> The `BLOB_READ_WRITE_TOKEN` is already set automatically when you link Blob Storage in Step 2.

### Step 4: Redeploy

After setting the environment variables:
1. Go to **Deployments** tab in Vercel.
2. Click the **⋯** menu on the latest deployment → **Redeploy**.

---

## Troubleshooting

### ❌ "Transfer code not found" on Receive page

**Cause:** The app is using local filesystem storage on Vercel (ephemeral — data is lost between requests).

**Fix:** Make sure both of these are set in Vercel Environment Variables:
- `STORAGE_BACKEND` = `vercel_blob`
- `BLOB_READ_WRITE_TOKEN` = *(auto-set when Blob is linked)*

Then **Redeploy** the project.

---

## Technical Notes

- **Storage Backend:** Switched by `STORAGE_BACKEND` env var (`local` for dev, `vercel_blob` for prod)
- **Multi-file uploads:** Multiple files are zipped server-side into a single download
- **Static files:** Served by FastAPI's `StaticFiles` mount from the `static/` directory
- **FastAPI adapter:** `Mangum` wraps the ASGI app for AWS Lambda compatibility; Vercel's `@vercel/python` handles it natively
