(() => {
  const dot = document.getElementById('dot');
  const label = document.getElementById('label');
  const shareBadge = document.getElementById('share-badge');
  const btnMic = document.getElementById('btn-mic');
  const btnBarge = document.getElementById('btn-barge');
  const btnPin = document.getElementById('btn-pin');
  const btnStopShare = document.getElementById('btn-stop-share');
  const btnMain = document.getElementById('btn-main');
  const btnEnd = document.getElementById('btn-end');

  function applyState(state) {
    if (!state || typeof state !== 'object') return;
    document.documentElement.dataset.theme = state.theme === 'light' ? 'light' : 'dark';
    const busy = state.sessionState === 'SPEAKING' || state.sessionState === 'THINKING';
    const text = state.stageBuildingTopic
      ? '建板中…'
      : state.sessionState === 'SPEAKING'
        ? '导师讲解中'
        : state.sessionState === 'THINKING'
          ? '思考中…'
          : state.connected
            ? (state.micActive ? '倾听中' : '已静音')
            : '连接中…';

    if (label) label.textContent = text;
    if (dot) {
      dot.className = 'dot' + (busy ? ' busy' : state.micActive ? '' : ' muted');
    }
    if (shareBadge) {
      shareBadge.textContent = state.screenShareActive ? '正在共享屏幕' : '未共享屏幕';
      shareBadge.className = 'badge' + (state.screenShareActive ? ' sharing' : '');
    }
    if (btnStopShare) {
      btnStopShare.className = state.screenShareActive ? '' : 'hidden';
    }
    if (btnMic) {
      btnMic.textContent = state.micActive ? '闭麦' : '开麦';
      btnMic.className = state.micActive ? 'primary' : '';
      btnMic.title = state.micActive ? '点击静音麦克风' : '点击开启麦克风';
    }
    if (btnBarge) {
      btnBarge.className = busy ? '' : 'hidden';
    }
    if (btnPin) {
      btnPin.className = (state.screenShareActive || state.cameraActive) ? '' : 'hidden';
    }
  }

  btnMic?.addEventListener('click', () => window.companionBridge?.sendAction('toggle_mic'));
  btnBarge?.addEventListener('click', () => window.companionBridge?.sendAction('barge_in'));
  btnPin?.addEventListener('click', () => window.companionBridge?.sendAction('capture_frame'));
  btnStopShare?.addEventListener('click', () => window.companionBridge?.sendAction('stop_share'));
  btnMain?.addEventListener('click', () => window.companionBridge?.sendAction('focus_main'));
  btnEnd?.addEventListener('click', () => window.companionBridge?.sendAction('end_call'));

  window.companionBridge?.onState(applyState);
})();
