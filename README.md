# Drime Backup for Home Assistant

Drime Backup adds your personal Drime workspace as a destination in **Settings → System → Backups**. Use Home Assistant to create encrypted backups, schedule them, manage retention, and download them for recovery.

---

## Installation

### Install from Marketplace

Open Drime Backup as a custom repository in Home Assistant Marketplace, select **Install**, and follow the prompts. The shortcut also opens HACS on older Home Assistant versions.

[![Open Drime Backup in Home Assistant Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=johanolfert&repository=drime-home-assistant&category=integration)

### Install manually

1. Download the Drime Backup ZIP under **Assets**. [Latest release](https://github.com/johanolfert/drime-home-assistant/releases/latest)
2. Extract the ZIP into your Home Assistant configuration directory. Confirm that `custom_components/drime_backup/manifest.json` is under the same directory as `configuration.yaml`.
3. Restart Home Assistant Core.

To update, copy the new integration files into the same location and restart Core.

## Configuration

Open **Settings → Devices & services → Add integration** and select **Drime Backup**. To connect another account, open the integration page and select **Add account**.

[![Add Drime Backup to Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=drime_backup)

### Sign in with Drime

1. Create a Drime application named **Home Assistant Backups**. Choose **A website or a server** and **A folder of its own**. [Drime Developer Console](https://app.drime.cloud/developers)
2. In the app’s **Settings**, add `https://my.home-assistant.io/redirect/oauth` as the redirect URL. In **Permissions**, enable `files.read`, `files.write`, and `folders.write`. [Drime OAuth setup](https://docs.drime.cloud/oauth/overview.md)
3. Choose **Sign in with Drime** in Home Assistant. Enter the app’s client ID and secret when prompted. You can also add them under **Settings → Devices & services → ⋮ → Application credentials**.
4. Sign in on Drime and select **Authorize**. Select **Link account** if My Home Assistant prompts you. If asked for your instance URL, use the address you normally use to open Home Assistant.
5. Confirm the backup folder name. Drime stores your backups under `Applications/<app name>/<backup folder>`.

### Use a personal API token

1. In Drime, open **Settings → Developers → API access tokens → Create token**. Choose **Restricted** and set **Files** and **Folders** to **Write**. [Drime API token setup](https://drime.cloud/support/integrations-and-api/api-tokens)
2. Choose **Use an API token** in Home Assistant, paste the token, and confirm the backup folder name. Drime stores your backups under `Home Assistant/<backup folder>`.

---

## Backups and recovery

1. Create a manual backup under **Settings → System → Backups**. Enable encryption and select **Drime Backup** as a destination.
2. After it finishes, confirm the backup appears in Drime and download it through Home Assistant to verify retrieval.
3. Add Drime to your automatic backup locations and save the emergency kit somewhere accessible if Home Assistant is offline. [Home Assistant backup guide](https://www.home-assistant.io/common-tasks/general/backups/)

To restore during onboarding, download the `.tar` archive from Drime and upload it to Home Assistant. For encrypted backups, use the key from your emergency kit. To reconnect an existing backup folder, use the same account, connection method, and folder name. For browser sign-in, reuse the same Drime application. Keep the accompanying `.metadata.json` files in Drime so Home Assistant can list the backups after reconnection.

## Storage and options

- **Storage permission required** appears when Drime’s usage figures are unavailable. For browser sign-in, enable `analytics.read` in the developer console, then select **Reconfigure → Connect storage diagnostics** and approve **See your usage statistics**. For API tokens, grant **Analytics** access.
- **Reconfigure → Rename backup folder** renames the existing folder. The integration’s options gear controls permanent deletion. With that option off, deleted backups go to Drime Trash.

## Source code

The integration files are in [`custom_components/drime_backup/`](custom_components/drime_backup/).
