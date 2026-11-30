// Help for a photo folder PhotoAtlas has no permission to read (status.unreadable).

/** DSM shared folder that holds a path like /volume1/photo/2024 -> "photo". */
export function shareOf(path) {
  const m = /^\/volume[^/]*\/([^/]+)/.exec(path || '');
  return m ? m[1] : path;
}

export function accessHelp(folder, admin) {
  if (!admin) return 'Ask your NAS administrator to give PhotoAtlas read access to this folder.';
  if (folder.kind === 'personal') {
    // Permissions on the "homes" shared folder don't reach the users' own folders.
    return (
      'In DSM File Station, right-click this Photos folder and choose Properties › Permission › Create. ' +
      'Pick System internal user › PhotoAtlas, allow Read, apply it to sub-folders and files, and save. Then rescan the library.'
    );
  }
  return (
    `In DSM, open Control Panel › Shared Folder, select “${shareOf(folder.path)}” and choose Edit › Permissions. ` +
    'Switch the list to System internal user, tick Read only for PhotoAtlas and save. Then rescan the library.'
  );
}
