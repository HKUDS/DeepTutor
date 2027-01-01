/** A Windows tray belongs to the main window, never to a particular core or page. */
export function createWindowTray({ window, createTray, buildMenu, showWindow, quit }) {
  let icon;

  function available() {
    return Boolean(icon && !icon.isDestroyed());
  }

  function destroy() {
    if (available()) icon.destroy();
    icon = undefined;
  }

  function disable() {
    if (icon && !window.isVisible()) showWindow();
    destroy();
  }

  function update(enabled, t) {
    if (!enabled) return disable();
    try {
      if (!available()) {
        icon = createTray();
        icon.setToolTip('Open DeepTutor');
        icon.on('click', showWindow);
        icon.on('double-click', showWindow);
      }
      icon.setContextMenu(buildMenu([
        { label: t('showWindow'), click: showWindow },
        { type: 'separator' },
        { label: t('quit'), click: quit },
      ]));
    } catch (error) {
      console.error('Windows tray unavailable:', error);
      disable();
    }
  }

  function hide() {
    if (!available()) return false;
    try {
      window.hide();
      return true;
    } catch (error) {
      console.error('Could not hide the window in the Windows tray:', error);
      disable();
      return false;
    }
  }

  // An explicit minimize must never quit the app, even without a usable tray.
  function minimize(t) {
    if (!available()) update(true, t);
    if (!hide()) window.minimize();
  }

  return { available, update, hide, minimize, destroy };
}
