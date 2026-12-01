// In-app confirmation dialog (instead of the browser's plain confirm box).
// ConfirmDialog.svelte, mounted once in App.svelte, shows `dialog.current`.
//
//   if (!(await ask({ title: 'Remove this link?', message: '…', confirm: 'Remove', danger: true }))) return;
//
// Options: title, message?, points? ([{ icon, text }]), confirm?, cancel?, danger?
class DialogState {
  current = $state.raw(null);
}
export const dialog = new DialogState();

export function ask(options) {
  dialog.current?.answer(false); // one at a time: a new question cancels the old one
  return new Promise((resolve) => {
    const request = {
      confirm: 'OK',
      cancel: 'Cancel',
      ...options,
      answer(value) {
        if (dialog.current === request) dialog.current = null;
        resolve(Boolean(value));
      },
    };
    dialog.current = request;
  });
}
