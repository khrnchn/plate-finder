"""JavaScript that runs inside the JPJ page while its window is open."""

# Reads the widget tree once, right after the form opens.
SEED_JS = """() => {
  if (!window.zk || !zk.Desktop) return null;
  const list = [];
  const walk = w => { for (; w; w = w.nextSibling) { list.push(w); if (w.firstChild) walk(w.firstChild); } };
  Object.values(zk.Desktop.all).forEach(d => walk(d.firstChild));
  if (!list.some(w => w.id === 'seriesCategoryComboBoxId')) return null;
  return {
    desktop: Object.keys(zk.Desktop.all)[0],
    widgets: list.map(w => {
      const items = [];
      if (/Combobox$/.test(w.className))
        for (let c = w.firstChild; c; c = c.nextSibling) if (c.getLabel) items.push([c.getLabel(), c.uuid]);
      return { uuid: w.uuid, id: w.id || '', cls: w.className || '',
               label: /Button$/.test(w.className) ? w.getLabel() || '' : '', items };
    }),
  };
}"""

FIND_INPUT_JS = """name => [...document.querySelectorAll('input')]
  .find(e => window.zk && zk.Widget && (zk.Widget.$(e) || {}).id === name) || null"""

BANNER_JS = """() => {
  const d = document.createElement('div');
  d.textContent = 'Plate finder is using this session. Keep this window open, and go back to the app.';
  d.style.cssText = 'position:fixed;inset:0;z-index:2147483647;display:grid;place-items:center;' +
    'background:#111;color:#fff;font:600 22px system-ui;padding:40px;text-align:center';
  document.body.appendChild(d);
}"""

CAPTCHA_JS = """() => {
  const imgs = [...document.images].filter(i => /captcha/i.test(i.src) && i.offsetParent !== null);
  return imgs.length ? imgs[imgs.length - 1].src : '';
}"""

MODAL_JS = """() => [...document.querySelectorAll('.z-window-modal,.z-window-highlighted,.z-errbox')]
  .filter(e => e.offsetHeight).map(e => e.innerText).join(' ')"""
