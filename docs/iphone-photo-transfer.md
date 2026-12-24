# Transfer selected photos directly to an iPhone album

The camera's existing Gallery and Favorites pages now have **Select photos**.
The transfer uses a local Apple Shortcut to save original JPEGs in a regular
Photos album named **Tiny Film Cam Photos**. No cloud service or credentials are
needed. If you use iCloud Photos, Photos may sync the saved copies according to
your ordinary iPhone settings; the camera itself does not upload them.

## One-time setup on the iPhone

1. In **Photos**, open **Albums** (under Collections on recent iOS versions).
   Tap the add button, choose **New Album** (not New Shared Album), and name it
   **Tiny Film Cam Photos**.
2. Open **Shortcuts**, tap **+**, and name the new shortcut exactly
   **Send Tiny Film Photos**.
3. Add these actions in this order. To choose an input variable, tap the
   action's input field, tap **Select Variable**, then tap the named variable
   in the editor. The initial input supplied by the camera is a text URL.

   | Action | Set its input / options to |
   | --- | --- |
   | Get Contents of URL | **Shortcut Input** (GET, default method) |
   | Get Dictionary Value | Key **photos**, from **Contents of URL** (the first action) |
   | Repeat with Each | **Dictionary Value** from the previous action |
   | ↳ Get Contents of URL | **Repeat Item** (GET) |
   | ↳ Save to Photo Album | **Contents of URL** from the action *inside the repeat*, album **Tiny Film Cam Photos** |
   | End Repeat | Leave the Repeat block in place |

   If **Shortcut Input** isn't offered as a variable, configure the shortcut to
   receive Text and URLs in its Details / Share Sheet input settings, and then
   select **Shortcut Input** in the first action. The camera launches it with
   text input, not as a share-sheet action.

   In recent iOS versions, search for **Save to Photo Album** and select the
   regular album in that action. The save action adds the downloaded image to
   Photos and the chosen album; do not add another save action. Optionally add
   **Show Alert** after End Repeat with text “Finished saving photos.”

4. Tap **Done**. On the first run, allow the Shortcut to access the camera's
   local network URL and add photos to your library. If local network access
   is denied, check Settings → Privacy & Security → Local Network and the
   Shortcuts permissions. Keep the iPhone connected to the camera's Wi-Fi
   while transferring.

No unsigned `.shortcut` file is required. The shortcut can be created
directly on the iPhone using the built-in actions, without trusting a
third-party shortcut or weakening iOS security protections.

## Every transfer

1. On the connected iPhone, open the camera's web gallery in Safari.
2. Open **Gallery** or **Favorites**, tap **Select photos**, and tap the JPEGs
   you want to transfer. Up to 50 original JPEGs are supported per batch.
   Videos and non-JPEG files are not selectable.
3. Tap **Send to iPhone** to prepare the batch, then **Open Shortcut** to
   launch the installed shortcut. Confirm the app launch if Safari asks.
4. Wait until the shortcut has finished and check **Tiny Film Cam Photos** in
   Photos. No camera files are deleted or moved. Running a transfer again may
   create duplicate copies, so check Photos before retrying.

If the transfer fails, stay on camera Wi-Fi, confirm the shortcut name and
permissions, and prepare it again. Start with a single photo to verify the
album on your phone. Links expire after 10 minutes and are lost on a web
service restart; selecting again creates a fresh link. An unavailable or
replaced selected photo causes the transfer to fail rather than silently
substitute another photo.

## How it works

The browser sends only the selected relative paths to the camera's
`POST /api/iphone-export` API. The camera validates those paths and binds them
to a random, short-lived in-memory token. The manifest lists absolute URLs
on the camera's local address. A user-initiated
`shortcuts://run-shortcut` link passes the manifest URL as text input.
Shortcuts reads the manifest and fetches selected JPEGs directly from the
camera, one at a time; no ZIP, upload or temporary image copies are made.
The token and selected photo fingerprints expire in 10 minutes.

This workflow was tested in a simulated web gallery; the physical Pi and
the real iPhone Shortcut still need a one-photo smoke test.

Apple references: [run a shortcut using a URL scheme](https://support.apple.com/guide/shortcuts/apd624386f42/ios),
[handling lists in Shortcuts](https://support.apple.com/guide/shortcuts/apd9ba41d21b/ios),
[Save to Photo Album action](https://support.apple.com/guide/shortcuts/share-actions-apdaf74d75a5/ios),
[create a regular Photos album](https://support.apple.com/guide/iphone/create-and-work-with-photo-albums-iphc0fc668ab/ios),
[Shortcut privacy settings](https://support.apple.com/guide/shortcuts/apd961a4fc65/ios).
