# Drime Backup for Home Assistant

Store Home Assistant backups in your personal Drime workspace. Drime Backup adds a storage location under **Settings → System → Backups**, where Home Assistant manages encryption, scheduled backups, retention and restore.

## Install manually

1. Download `Drime-Backup-0.3.2.zip` from [Downloads](https://github.com/johanolfert/drime-home-assistant/blob/main/downloads/Drime-Backup-0.3.2.zip). On GitHub, choose **Download raw file**. You can also copy the integration from the source tree.
2. Extract the archive and copy the `drime_backup` folder into `custom_components` in your Home Assistant configuration directory. Create `custom_components` if needed. The resulting file path should be `<config>/custom_components/drime_backup/manifest.json`, with `configuration.yaml` in `<config>`.
3. Restart Home Assistant Core. Go to **Settings → Devices & services → Add integration**, then choose **Drime Backup**. If Drime Backup is already installed, open its integration page and select **Add account**.
4. Choose one of the two connection methods below. For updates, replace the integration files and restart Core. Your existing connection can continue using its current settings.

## Connect using Drime sign-in

1. In the **Drime Developer Console**, create an application named **Home Assistant Backups**. Choose **A website or a server** and **A folder of its own**. [Drime Developer Console](https://app.drime.cloud/developers)
2. In the Drime app’s **Settings**, add exactly `https://my.home-assistant.io/redirect/oauth` as a redirect URL. In **Permissions**, enable `files.read`, `files.write` and `folders.write`. Enable `analytics.read` as well if you want storage readings. [Drime OAuth setup](https://docs.drime.cloud/oauth/overview.md)
3. Copy the client ID and secret from Drime. In Home Assistant, choose **Sign in with Drime** and enter these values in its application credentials prompt. You can also enter them under **Settings → Devices & services → ⋮ → Application credentials**. Keep the secret in Home Assistant. [Home Assistant Application Credentials](https://www.home-assistant.io/integrations/application_credentials/)
4. Sign in on Drime, select **Authorize**, then choose **Link account** if My Home Assistant prompts you. If asked for an instance URL, enter the address you normally use to open your own Home Assistant.
5. Accept the suggested backup folder name or choose your own. Your backups will appear under `Applications/<app name>/<backup folder>` in Drime. Record the app and folder names so you can reconnect later.

## Connect using a personal API token

1. In Drime, go to **Settings → Developers → API access tokens → Create token**. Choose **Restricted** and set **Files** and **Folders** to **Write**. Grant **Analytics** access if you want storage readings. [Drime API tokens](https://drime.cloud/support/integrations-and-api/api-tokens)
2. In the integration setup, choose **Use an API token**, paste the token into Home Assistant and confirm the backup folder name. Backups appear under `Home Assistant/<backup folder>` in your personal Drime workspace.

## Verify backups and enable the schedule

1. Open **Settings → System → Backups** and create a manual backup. Select **Drime Backup** as a destination and enable encryption.
2. Wait for the backup to finish. Confirm it appears in Drime, then download it from Home Assistant using the Drime location to confirm it can be retrieved.
3. Enable **Drime Backup** as a location in Home Assistant’s automatic backup settings. Save the Home Assistant backup emergency kit somewhere you can access if Home Assistant is offline. [Home Assistant backup guide](https://www.home-assistant.io/common-tasks/general/backups/)

## Check storage and manage the connection

- The Drime Backup service displays drive state, used storage and remaining storage. If browser sign-in shows **Storage permission required**, enable `analytics.read` in the Drime developer console and choose **Reconfigure → Connect storage diagnostics** from the integration entry menu. Sign in again and approve **See your usage statistics**.
- **Reconfigure → Rename backup folder** renames the existing folder. The options gear controls permanent deletion. With permanent deletion off, removed backup files go to Drime Trash.
- If setup reports that the account is already configured, use the existing entry. Use **Reconfigure** for its folder and storage settings.

## Recover a backup

Download the `.tar` file from Drime and upload it during Home Assistant onboarding. You will need the emergency kit’s encryption key for an encrypted backup. To reconnect to an existing backup folder from a running Home Assistant instance, use the same Drime account, connection method and folder name. For browser sign-in, use the same Drime app registration. Keep the adjacent `.metadata.json` files in Drime so the integration can list those backups in Home Assistant.
