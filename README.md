# Intune Packager

A Windows GUI tool for packaging software into `.intunewin` format and uploading it to Microsoft Intune via the Graph API — no browser-based upload, no manual steps.

## Features

- Wraps [IntuneWinAppUtil.exe](https://github.com/microsoft/Microsoft-Win32-Content-Prep-Tool) to produce `.intunewin` files
- Auto-generates filenames following a consistent naming convention
- Full Intune Win32 app upload via Microsoft Graph API
- **Parallel chunked Azure Blob upload** (10 concurrent threads, 6 MB blocks) for fast large-file uploads
- Detection rules: File/Folder, Registry, or MSI Product Code
- Settings persisted locally — enter tenant/client ID once
- Dark UI built with `customtkinter`

## Naming convention

```
{ID:06d}_{Publisher}_{AppName}_{Version}_{Arch}.intunewin
```

Example: `000042_Adobe_AcrobatReader_24.0.0_x64.intunewin`

The ID auto-increments with each package.

## Stack

- Python 3.9+ + `customtkinter` (GUI)
- `msal` (Microsoft authentication — device code flow)
- `requests` (Graph API + Azure Blob upload)

## Setup

### Prerequisites

- Python 3.9+ installed on Windows 11
- [IntuneWinAppUtil.exe](https://github.com/microsoft/Microsoft-Win32-Content-Prep-Tool/releases) downloaded
- An Azure App Registration (see below)

### Install

```bash
git clone https://github.com/fixxxie/intune-packager
cd intune-packager
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements.txt
```

### Run

```bash
python main.py
```

## Azure App Registration

Before uploading to Intune, create an app registration in [Azure Portal](https://portal.azure.com):

1. **Azure Portal** → App registrations → New registration
2. **API permissions** → Add a permission → Microsoft Graph → Delegated → `DeviceManagementApps.ReadWrite.All` → Grant admin consent
3. **Authentication** → Enable **Allow public client flows**
4. Copy the **Tenant ID** and **Client ID** into the Settings tab

## Usage

### 📦 Package tab

1. Fill in Package ID, Publisher, App Name, Version, Architecture
2. Select the source folder and setup file
3. Select an output folder
4. Click **Package Now** — the `.intunewin` file is created with the correct filename

### ☁️ Upload tab

1. Select the `.intunewin` file (auto-filled after packaging)
2. Fill in display name, install/uninstall commands, detection rule
3. Click **Authenticate** — a browser window opens for Microsoft login (one-time per session)
4. Click **Upload to Intune** — progress bar shows real-time upload status

### ⚙️ Settings tab

Enter your Tenant ID, Client ID, and path to `IntuneWinAppUtil.exe`. Saved locally for future sessions.

## Upload performance

Large files are uploaded using Azure Block Blob protocol with 10 parallel threads and 6 MB blocks. A 500 MB installer typically uploads in under 2 minutes on a good connection.
