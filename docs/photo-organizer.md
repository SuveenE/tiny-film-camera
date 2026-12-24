# Organize your photos

From the phone gallery, tap **Organize** to open the photo library's compact contact sheet. Tap any thumbnail to view the original photo and switch between any saved looks. The organizer handles still photos, not video clips; video clips remain available in Gallery.

- Choose a folder, then tap **Date & time** to optionally apply a calendar date and a start and end time to narrow the contact sheet. Dates and times use the camera's capture clock; older photos without the standard camera filename use the file's local modification time.
- Tap **Select** to select individual photos, **Select day** to select that visible date group, or **Select all** to select only the current filtered view. Choose **Move to…** to put them in a named folder, make a new folder, or return them to Unfiled.
- Each captured frame is one tile; a small badge counts its saved looks. The original and all saved looks stay together, including looks created later.
- A folder is a logical album saved privately on the camera in the captures directory's `.photo-folders.json`. Moving doesn't rename or copy files, change gallery URLs, or take extra image storage. All photos remain visible in Gallery. Removing a folder returns its images to Unfiled rather than deleting files.
- **Delete** in selection mode asks for confirmation before permanently removing the selected photo families (originals, saved looks, and associated sidecar files). If the saved looks change between selection and confirmation, the server rejects the stale request. A failed deletion may have partially removed files; refresh to verify what remains.

When manually backing up the captures directory, include the hidden folder index if you want to preserve folder membership.
