/** A Windows tray belongs to the main window, never to a particular core or page. */
export function createWindowTray({ window, createTray, buildMenu, showWindow, quit }) {
  let icon;

  function destroy() {
    if (icon && !icon.isDestroyed()) icon.destroy();
    icon = undefined;
  }

  function disable() {
    if (icon && !window.isVisible()) showWindow();
    destroy();
  }

  function update(enabled, t) {
    if (!enabled) return disable();
    try {
      if (!icon) {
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
    if (!icon || icon.isDestroyed()) return false;
    window.hide();
    return true;
  }

  return { get enabled() { return Boolean(icon); }, update, hide, destroy };
}
