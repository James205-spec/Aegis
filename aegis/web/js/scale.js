// i18n: all texts from the catalog
/* Anzeigegröße für große Monitore (2026-11-28).
 *
 * Ægis ist in Pixeln gestaltet – auf einem Laptop passt das, auf 27 und 32 Zoll (2560×1440, 3840×2160, Mac Retina
 * „wie 2560×1440“) wirkte alles winzig und verloren in der Mitte. Dieses Skript läuft vor dem ersten Bild (klassisch,
 * nicht als Modul) und vergrößert die ganze Oberfläche mit CSS `zoom`, wie Strg/Cmd + „+“ – nur automatisch.
 *
 * Automatisch: Maßstab = Bildschirm ÷ Full HD (1920×1080), höchstens 2, und nur so weit, dass im Fenster noch
 * mindestens 1280×900 Punkte Platz bleiben (halbes Fenster auf 4K, Browser mit Leisten). Bis Full HD und auf
 * Handy/Tablet bleibt alles wie bisher (Maßstab 1). Von Hand: Profil → Anzeige (gilt je Gerät, localStorage).
 *
 * Für Skripte: window.aegisScale = { scale, k, vk, auto, wahl }. k rechnet getBoundingClientRect/clientX (Bildpunkte
 * im Fenster) in CSS-Pixel der Seite um (Wert ÷ k); vk gleicht vh/vw aus, die manche Engines mitvergrößern.
 */
(function () {
  'use strict';
  var KEY = 'aegis.anzeige';
  var root = document.documentElement;

  var override = null; // falls localStorage nicht geht (privates Fenster): gilt bis zum Neuladen
  function choice() {
    if (override) return override;
    try { return localStorage.getItem(KEY) || 'auto'; } catch (e) { return 'auto'; }
  }

  function autoScale(w, h) {
    var sw = (window.screen && screen.width) || w;
    var sh = (window.screen && screen.height) || h;
    // Hochkant-Monitor: kurze Seite mit Full HD vergleichen
    var monitor = Math.min(Math.max(sw, sh) / 1920, Math.min(sw, sh) / 1080);
    var room = Math.min(w / 1280, h / 900);
    var s = Math.min(monitor, room, 2);
    if (!(s > 1) || w <= 820) return 1;
    return Math.floor(s * 20) / 20; // in 5-%-Schritten, damit kleines Ziehen am Fenster nichts springen lässt
  }

  function measure(scale) {
    // Wie rechnet diese Engine? Ein 100-px-Kästchen und ein 100vh-Kästchen ausmessen.
    var probe = document.createElement('div');
    probe.style.cssText = 'position:fixed;left:0;top:0;width:100px;height:100vh;visibility:hidden;pointer-events:none';
    root.appendChild(probe);
    var box = probe.getBoundingClientRect();
    root.removeChild(probe);
    var k = box.width / 100 || 1;
    var vhScaled = window.innerHeight ? box.height / window.innerHeight : 1;
    return { k: k, vk: vhScaled > 1.02 ? 1 / scale : 1 };
  }

  function apply() {
    var w = window.innerWidth; var h = window.innerHeight;
    var wahl = choice();
    var auto = autoScale(w, h);
    var scale = wahl === 'auto' ? auto : Math.max(0.8, Math.min(2.5, parseFloat(wahl) || 1));
    if (w <= 820 && wahl === 'auto') scale = 1;
    var prev = window.aegisScale;
    if (prev && prev.scale === scale && prev.wahl === wahl) { prev.auto = auto; return; }
    if (scale === 1) {
      root.style.removeProperty('zoom');
      root.removeAttribute('data-zoom');
      root.style.removeProperty('--ui-scale');
      root.style.removeProperty('--vk');
      window.aegisScale = { scale: 1, k: 1, vk: 1, auto: auto, wahl: wahl };
    } else {
      root.style.zoom = String(scale);
      root.setAttribute('data-zoom', '');
      root.style.setProperty('--ui-scale', String(scale));
      var m = measure(scale);
      root.style.setProperty('--vk', String(m.vk));
      window.aegisScale = { scale: scale, k: m.k, vk: m.vk, auto: auto, wahl: wahl };
    }
    // Breite Seiten bekommen mehr Platz, sobald nach dem Vergrößern noch viel Breite übrig ist
    root.classList.toggle('breit', w / scale >= 1760);
    if (prev) window.dispatchEvent(new CustomEvent('aegis:anzeige', { detail: window.aegisScale }));
  }

  window.aegisSetScale = function (value) {
    var v = !value || value === 'auto' ? 'auto' : String(value);
    override = v;
    try {
      if (v === 'auto') localStorage.removeItem(KEY); else localStorage.setItem(KEY, v);
      override = null;
    } catch (e) { /* bleibt in override */ }
    window.aegisScale = null;
    apply();
    window.dispatchEvent(new CustomEvent('aegis:anzeige', { detail: window.aegisScale }));
  };

  apply();
  var timer = 0;
  window.addEventListener('resize', function () { clearTimeout(timer); timer = setTimeout(apply, 120); });
})();
