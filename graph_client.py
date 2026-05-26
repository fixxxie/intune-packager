"""
Graph API client for Intune Win32 app upload.

Upload flow:
  1.  Authenticate via MSAL device-code flow
  2.  Create Win32LobApp in Graph API
  3.  Create content version
  4.  Create file entry → receive Azure Blob SAS URI
  5.  Upload encrypted content to Azure Blob in parallel 6 MB blocks
  6.  Commit block list → commit file → commit content version on app
"""

import base64
import json
import os
import tempfile
import threading
import time
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Optional

import msal
import requests

GRAPH_BASE = "https://graph.microsoft.com/beta"
CHUNK_SIZE = 6 * 1024 * 1024   # 6 MB — matches official tooling
MAX_WORKERS = 10                 # parallel upload threads


# ---------------------------------------------------------------------------
# .intunewin parsing
# ---------------------------------------------------------------------------

def parse_intunewin(path: str) -> dict:
    """Extract metadata + encryption info from a .intunewin (zip) file."""
    with zipfile.ZipFile(path, 'r') as z:
        enc_size = z.getinfo('IntunePackage.intunewin').file_size

        with z.open('Detection.xml') as fh:
            root = ET.parse(fh).getroot()

    unenc_size = int(root.findtext('UnencryptedContentSize') or '0')
    enc_node = root.find('EncryptionInfo')

    if enc_node is None:
        raise ValueError("Detection.xml missing <EncryptionInfo>")

    def t(tag):
        return enc_node.findtext(tag, '')

    return {
        'encrypted_size':   enc_size,
        'unencrypted_size': unenc_size,
        'setup_file':       root.findtext('SetupFile', ''),
        'encryption_info': {
            'encryptionKey':        t('EncryptionKey'),
            'macKey':               t('MacKey'),
            'initializationVector': t('InitializationVector'),
            'mac':                  t('Mac'),
            'profileIdentifier':    t('ProfileIdentifier') or 'ProfileVersion1',
            'fileDigest':           t('FileDigest'),
            'fileDigestAlgorithm':  t('FileDigestAlgorithm') or 'SHA256',
        },
    }


# ---------------------------------------------------------------------------
# Azure Blob parallel upload
# ---------------------------------------------------------------------------

def _upload_to_azure(sas_uri: str, file_path: str, progress_cb: Optional[Callable] = None):
    """
    Upload a file to Azure Blob Storage using parallel block uploads.
    Blocks are uploaded concurrently then committed in order.
    """
    file_size = os.path.getsize(file_path)
    if file_size == 0:
        raise ValueError("File to upload is empty")

    # Read all chunks up-front so threads don't fight over the file handle.
    chunks: list[tuple[int, str, bytes]] = []
    with open(file_path, 'rb') as fh:
        i = 0
        while True:
            data = fh.read(CHUNK_SIZE)
            if not data:
                break
            block_id = base64.b64encode(str(i).zfill(8).encode()).decode()
            chunks.append((i, block_id, data))
            i += 1

    uploaded = [0]
    lock = threading.Lock()

    def upload_block(chunk: tuple):
        _, block_id, data = chunk
        url = f"{sas_uri}&comp=block&blockid={requests.utils.quote(block_id)}"
        resp = requests.put(
            url, data=data,
            headers={
                'Content-Type': 'application/octet-stream',
                'x-ms-blob-type': 'BlockBlob',
            },
            timeout=300,
        )
        resp.raise_for_status()
        with lock:
            uploaded[0] += len(data)
            if progress_cb:
                progress_cb(uploaded[0] / file_size)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(upload_block, c) for c in chunks]
        for fut in as_completed(futures):
            fut.result()   # re-raises any exception

    # Commit block list (must be in original sequential order)
    block_list_xml = (
        '<?xml version="1.0" encoding="utf-8"?><BlockList>' +
        ''.join(f'<Latest>{c[1]}</Latest>' for c in chunks) +
        '</BlockList>'
    )
    resp = requests.put(
        f"{sas_uri}&comp=blocklist",
        data=block_list_xml.encode('utf-8'),
        headers={'Content-Type': 'application/xml'},
        timeout=60,
    )
    resp.raise_for_status()


# ---------------------------------------------------------------------------
# Graph API client
# ---------------------------------------------------------------------------

class GraphClient:
    SCOPES = ["DeviceManagementApps.ReadWrite.All"]

    def __init__(self, tenant_id: str, client_id: str):
        self.tenant_id = tenant_id
        self.client_id = client_id
        self.token: Optional[str] = None
        self._app = msal.PublicClientApplication(
            client_id,
            authority=f"https://login.microsoftonline.com/{tenant_id}",
        )
        self._flow = None

    # -- Auth ----------------------------------------------------------------

    def start_device_flow(self) -> dict:
        """Begin device-code flow. Returns dict with user_code + verification_uri."""
        self._flow = self._app.initiate_device_flow(scopes=self.SCOPES)
        if 'user_code' not in self._flow:
            raise RuntimeError(f"Device flow error: {self._flow.get('error_description')}")
        return self._flow

    def complete_device_flow(self) -> bool:
        """Block until the user completes login. Returns True on success."""
        result = self._app.acquire_token_by_device_flow(self._flow)
        if 'access_token' in result:
            self.token = result['access_token']
            return True
        return False

    # -- HTTP helpers --------------------------------------------------------

    def _h(self):
        return {'Authorization': f'Bearer {self.token}', 'Content-Type': 'application/json'}

    def _get(self, path: str) -> dict:
        r = requests.get(f"{GRAPH_BASE}{path}", headers=self._h(), timeout=30)
        r.raise_for_status()
        return r.json()

    def _post(self, path: str, body: dict) -> dict:
        r = requests.post(f"{GRAPH_BASE}{path}", headers=self._h(), json=body, timeout=30)
        r.raise_for_status()
        return r.json()

    def _patch(self, path: str, body: dict):
        r = requests.patch(f"{GRAPH_BASE}{path}", headers=self._h(), json=body, timeout=30)
        r.raise_for_status()

    def _poll(self, path: str, key: str, success_value: str, interval=2, attempts=30) -> dict:
        """Poll a Graph endpoint until a field reaches the expected value."""
        for _ in range(attempts):
            time.sleep(interval)
            data = self._get(path)
            state = data.get(key, '')
            if state == success_value:
                return data
            if 'Failed' in state or 'Error' in state:
                raise RuntimeError(f"Upload state failure: {state}")
        raise TimeoutError(f"Timed out waiting for {key}={success_value}")

    # -- Intune operations ---------------------------------------------------

    def create_win32_app(self, info: dict) -> str:
        """Create a Win32LobApp in Intune. Returns the new app ID."""
        body = {
            "@odata.type": "#microsoft.graph.win32LobApp",
            "displayName":                  info['display_name'],
            "description":                  info.get('description', ''),
            "publisher":                    info['publisher'],
            "appVersion":                   info.get('version', ''),
            "installCommandLine":           info['install_cmd'],
            "uninstallCommandLine":         info['uninstall_cmd'],
            "applicableArchitectures":      info.get('architecture', 'x64'),
            "minimumSupportedWindowsRelease": info.get('min_os', '21H2'),
            "installExperience": {
                "@odata.type": "microsoft.graph.win32LobAppInstallExperience",
                "runAsAccount":          info.get('run_as', 'system'),
                "deviceRestartBehavior": info.get('restart_behavior', 'basedOnReturnCode'),
            },
            "returnCodes": [
                {"returnCode": 0,    "type": "success"},
                {"returnCode": 1707, "type": "success"},
                {"returnCode": 3010, "type": "softReboot"},
                {"returnCode": 1641, "type": "hardReboot"},
                {"returnCode": 1618, "type": "retry"},
            ],
            "detectionRules":    [info['detection_rule']],
            "requirementRules":  [],
        }
        return self._post("/deviceAppManagement/mobileApps", body)['id']

    def upload_content(self, app_id: str, intunewin_path: str, progress_cb: Optional[Callable] = None):
        """
        Full content-upload flow:
          content version → file entry → Azure blob upload → commit.
        progress_cb(float 0-1) is called during the blob upload.
        """
        meta = parse_intunewin(intunewin_path)
        base = f"/deviceAppManagement/mobileApps/{app_id}/microsoft.graph.win32LobApp"

        # 1. Content version
        version_id = self._post(f"{base}/contentVersions", {})['id']

        # 2. File entry
        file_id = self._post(f"{base}/contentVersions/{version_id}/files", {
            "name":          "IntunePackage.intunewin",
            "size":          meta['unencrypted_size'],
            "sizeEncrypted": meta['encrypted_size'],
            "isDependency":  False,
            "manifest":      None,
        })['id']

        # 3. Wait for Azure SAS URI
        file_path_api = f"{base}/contentVersions/{version_id}/files/{file_id}"
        state = self._poll(file_path_api, 'uploadState', 'azureStorageUriRequestSuccess')
        sas_uri = state['azureStorageUri']

        # 4. Extract encrypted content and upload in parallel
        with tempfile.TemporaryDirectory() as tmp:
            enc_path = os.path.join(tmp, 'IntunePackage.intunewin')
            with zipfile.ZipFile(intunewin_path, 'r') as z:
                z.extract('IntunePackage.intunewin', tmp)
            _upload_to_azure(sas_uri, enc_path, progress_cb)

        # 5. Commit file
        self._post(f"{file_path_api}/commit", {"fileEncryptionInfo": meta['encryption_info']})
        self._poll(file_path_api, 'uploadState', 'commitFileSuccess')

        # 6. Commit content version on the app
        self._patch(f"/deviceAppManagement/mobileApps/{app_id}", {
            "@odata.type":              "#microsoft.graph.win32LobApp",
            "committedContentVersion":  version_id,
        })
