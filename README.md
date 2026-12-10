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

### Before you start

1. If you're new to Drime, create an account and complete the sign-up verification if prompted. Then sign in to Drime in your browser and open your personal Drive. [Create a Drime account](https://drime.cloud/support/getting-started/create-an-account)
2. Open Home Assistant as an administrator. Keep your Drime and Home Assistant tabs open so you can move between them during setup.
3. Choose one setup method below. **Sign in with Drime** gives Home Assistant access to a dedicated folder through a Drime app you register. **Use a personal API token** connects to your own Drime account using a token you create in Drime Settings.

In Home Assistant, start the setup from **Settings → Devices & services → Add integration → Drime Backup**. If the integration is already installed and you want to connect another account, open Drime Backup and select **Add account**. The shortcut below opens setup on your instance once My Home Assistant is configured.

[![Add Drime Backup to Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=drime_backup)

### Sign in with Drime

#### 1. Register an application in Drime

1. Open the [Drime Developer Console](https://app.drime.cloud/developers) while signed in and click **Create application**.
2. Name the application **Home Assistant Backups**. For **What are you building?**, choose **A website or a server**. For **What does it need to reach?**, choose **A folder of its own**.
3. Review the Drime API terms and accept them if you agree, then create the application. The app can be used for your own Home Assistant while it is in **Development**. [Drime application setup](https://docs.drime.cloud/oauth/overview.md)
4. In the app’s **Settings**, copy the **Client ID** and **Secret key**. Drime shows the secret only once. Keep it in a password manager until you enter it into Home Assistant.

#### 2. Set the redirect URL and permissions

1. In the Drime application’s **Settings**, find the redirect URLs and add `https://my.home-assistant.io/redirect/oauth` exactly as shown, then save. This is the address Drime sends your browser back to after authorizing the app.
2. Open **Permissions** for the same application. Enable `files.read`, `files.write`, and `folders.write`. If you want the **Used storage** and **Remaining storage** sensors, enable `analytics.read` as well. You'll grant that optional permission from Home Assistant after setup. [Drime permission reference](https://docs.drime.cloud/oauth/scopes.md)

#### 3. Connect the account in Home Assistant

1. Start the Drime Backup setup in Home Assistant and choose **Sign in with Drime**. If Home Assistant asks for application credentials, paste the Drime **Client ID** and **Secret key** into the client ID and client secret fields. If the prompt is missing, add those credentials under **Settings → Devices & services → ⋮ → Application credentials**, then return to setup. [Home Assistant Application Credentials](https://www.home-assistant.io/integrations/application_credentials/)
2. Continue to Drime. Confirm that the consent page shows the Drime account you want to use and the dedicated application folder. Click **Authorize**.
3. On the My Home Assistant page, select **Link account** if prompted. If this is your first time using My Home Assistant, enter the address you normally use to open your Home Assistant instance, save it, and continue back to Home Assistant. The instance address is separate from the redirect URL you saved in Drime. [My Home Assistant](https://my.home-assistant.io/)
4. Back in Home Assistant, accept the suggested backup folder name or enter your own, then submit. For the app name above, the location in your personal Drime Drive is `Applications/Home Assistant Backups/<backup folder>`. Drime creates the application folder after authorization. [How Drime application folders work](https://docs.drime.cloud/oauth/app-folder.md)
5. Confirm Drime Backup appears under **Settings → Devices & services**. If you enabled `analytics.read`, open the Drime entry’s **⋮ → Reconfigure → Connect storage diagnostics**, sign in again, and approve **See your usage statistics**.

### Use a personal API token

1. In your personal Drime Drive, click your avatar and open **Settings → Developers → API access tokens → Create token**.
2. Name the token **Home Assistant Backups**. Choose **Restricted** and set **Files** and **Folders** to **Write**. Set **Analytics** to **Access** if you want the storage sensors.
3. Click **Create** and **Copy**. Drime shows the token only once. [Drime API token setup](https://drime.cloud/support/integrations-and-api/api-tokens)
4. In Home Assistant, start Drime Backup setup and choose **Use an API token**. Paste the token, accept or enter the backup folder name, and submit. Your backup location is `Home Assistant/<backup folder>` in your personal Drime Drive.

---

## Backups and recovery

1. In Home Assistant, open **Settings → System → Backups** and create a manual backup. Select **Drime Backup** as a destination and use encryption.
2. When the backup finishes, open the Drime folder for your setup method and look for the backup archive and its accompanying metadata file. Open that backup in Home Assistant and download the copy stored in Drime to verify retrieval.
3. Once the test works, include **Drime Backup** in your automatic backup locations. Save the Home Assistant emergency kit somewhere you can access if the instance is offline. [Home Assistant backup guide](https://www.home-assistant.io/common-tasks/general/backups/)

To restore during onboarding, download the `.tar` archive from Drime and upload it to Home Assistant. For encrypted backups, use the key from your emergency kit. To reconnect an existing backup folder, use the same account, connection method, and folder name. For browser sign-in, reuse the same Drime application. Keep the accompanying `.metadata.json` files in Drime so Home Assistant can list the backups after reconnection.

## Storage and options

- **Storage permission required** appears when Drime’s usage figures are unavailable. For browser sign-in, enable `analytics.read` in the developer console, then select **Reconfigure → Connect storage diagnostics** and approve **See your usage statistics**. For API tokens, grant **Analytics** access.
- **Reconfigure → Rename backup folder** renames the existing folder. The integration’s options gear controls permanent deletion. With that option off, deleted backups go to Drime Trash.

## Source code

The integration files are in [`custom_components/drime_backup/`](custom_components/drime_backup/).
