"""CSS y JavaScript que la hoja web inyecta en Chromium (window.lnc)."""
from .diff import DIFF_JS

_NO_KIND = ":not(.juego):not(.carta):not(.nota):not(.cita)"
_NO_BORDER = ":not(.simple):not(.redondeado):not(.sin-borde)"
_PLAIN_FRAME = "p.marco" + _NO_KIND + _NO_BORDER


def _join_frames(kind, border):
    """Une párrafos seguidos del mismo tipo y borde de recuadro en una sola caja, como div.marco en el EPUB."""
    full = kind + border
    # Para el borde propio del tipo, «kind:has(+ kind)» seguido de la negación del borde evita unir con otro borde.
    before = f"{kind}:has(+ {kind}){border}:has(+ {border})" if border == _NO_BORDER else f"{full}:has(+ {full})"
    return (
        f"#lnc-sheet {full} + {full} {{ margin-top: 0; padding-top: 0.15em; border-top: 0;"
        " border-top-left-radius: 0; border-top-right-radius: 0; }\n"
        f"#lnc-sheet {before} {{ margin-bottom: 0; padding-bottom: 0.15em; border-bottom: 0;"
        " border-bottom-left-radius: 0; border-bottom-right-radius: 0; }\n"
    )


def _game_frame_css(selector):
    """Aspecto «Pantalla de juego» y corte de su brillo entre párrafos seguidos del mismo recuadro."""
    return (
        f"#lnc-sheet {selector} {{ border: 0; border-radius: 5px; background-color: #000000;"
        " box-shadow: 0 0 10px 1px #00219b; color: #ffffff; padding: 0.6em 1.2em;"
        " text-shadow: -1px 0 10px #004fff, -1px 0 6px #002775; }\n"
        f"#lnc-sheet {selector}:has(+ {selector}) {{ clip-path: inset(-18px -18px 0 -18px); }}\n"
        f"#lnc-sheet {selector} + {selector} {{ clip-path: inset(0 -18px -18px -18px); }}\n"
        f"#lnc-sheet {selector} + {selector}:has(+ {selector}) {{ clip-path: inset(0 -18px 0 -18px); }}\n"
    )


GAME_BOX_CSS = _game_frame_css(_PLAIN_FRAME)

SHEET_CSS = ("""
#lnc-sheet { outline: none; min-height: 90vh; position: relative; z-index: 1; }
#lnc-sheet .lnc-obj { user-select: none; cursor: default; opacity: 0.95; text-align: center; }
#lnc-sheet .lnc-obj.img-left { text-align: left; }
#lnc-sheet .lnc-obj.img-right { text-align: right; }
#lnc-sheet .lnc-obj img { max-width: 100%; max-height: 60vh; -webkit-user-drag: none; }
#lnc-sheet .lnc-obj.img-justify img { width: 100%; height: auto; max-height: none; }
#lnc-sheet p.lnc-break { text-align: center; text-indent: 0; color: #888888; }
#lnc-sheet p.marco { text-indent: 0; text-align: left; margin: 1em 0; padding: 0.5em 0.9em;
                     border: 3px double #777777; font-family: sans-serif; font-size: 0.95em;
                     overflow-wrap: break-word; }
""" + _game_frame_css("p.marco.juego") + """
#lnc-sheet p.marco.carta { border: 1px solid #b9a77f; border-radius: 3px; background-color: #fbf6e9;
                           color: #3a3226; font-family: serif; font-style: italic; }
#lnc-sheet p.marco.nota { border: 0; border-left: 4px solid #8a8a8a; background-color: #f2f2f2;
                          color: #333333; font-size: 0.85em; }
#lnc-sheet p.marco.cita { border: 0; border-top: 1px solid #999999; border-bottom: 1px solid #999999;
                          font-family: serif; font-size: 1.1em; font-style: italic; text-align: center; }
#lnc-sheet p.marco.simple { border: 1px solid #777777; }
#lnc-sheet p.marco.redondeado { border: 1px solid #777777; border-radius: 8px; }
#lnc-sheet p.marco.sin-borde { border: 0; box-shadow: none; }
#lnc-sheet p.marco.center { text-align: center; }
#lnc-sheet p.marco.right { text-align: right; }
""" + "".join(_join_frames(k, b) for k in ("p.marco" + _NO_KIND, "p.marco.juego", "p.marco.carta",
                                           "p.marco.nota", "p.marco.cita")
              for b in (_NO_BORDER, ".simple", ".redondeado", ".sin-borde")) + """
#lnc-sheet span.nota { font-size: 0.8em; color: #6b5a1e; background: #fff3cd; border-radius: 3px; padding: 0 0.3em; }
#lnc-sheet span.nota::before { content: "Nota: "; font-weight: bold; }
#lnc-sheet [style*="lnc-mono"] { font-family: Consolas, monospace !important; }
/* Tabla: cada fila un párrafo p.tabla con sus celdas en cajas (websheet._cells), como en el EPUB: el texto largo
   baja de línea dentro de su celda. Los bordes, los que deja la tabla (sus clases sin-…) */
#lnc-sheet p.tabla { display: flex; text-indent: 0; margin: 0; padding: 0; border: 1px solid #888888; border-top: 0; }
#lnc-sheet p.tabla:not(p.tabla + p.tabla) { border-top: 1px solid #888888; }
#lnc-sheet p.tabla > :is(.lnc-cell, .lnc-covered) { flex: 1 1 0; min-width: 0; padding: 0.2em 0.4em; overflow-wrap: anywhere; }
#lnc-sheet p.tabla[data-lnc-grid] > :is(.lnc-cell, .lnc-covered) { flex: 0 0 auto; box-sizing: border-box; }
#lnc-sheet p.tabla > .lnc-covered { min-height: 1em; }
#lnc-sheet p.tabla > :is(.lnc-cell, .lnc-covered) ~ :is(.lnc-cell, .lnc-covered) { border-left: 1px solid #888888; }
#lnc-sheet p.tabla > .lnc-bar { display: none; }
#lnc-sheet p.tabla.cabecera { font-weight: bold; background: rgba(128, 128, 128, 0.15); }
#lnc-sheet p.tabla.sin-izquierda { border-left: 0; } #lnc-sheet p.tabla.sin-derecha { border-right: 0; }
#lnc-sheet p.tabla.sin-verticales > :is(.lnc-cell, .lnc-covered) ~ :is(.lnc-cell, .lnc-covered) { border-left: 0; }
#lnc-sheet p.tabla.sin-arriba:not(p.tabla + p.tabla) { border-top: 0; }
#lnc-sheet p.tabla.sin-horizontales:has(+ p.tabla) { border-bottom: 0; }
#lnc-sheet p.tabla.sin-abajo:not(:has(+ p.tabla)) { border-bottom: 0; }
/* Estilos de tabla. Cebra: la fila par la marca websheet.page (data-lnc-par), que sabe dónde empieza cada tabla */
#lnc-sheet p.tabla.cebra[data-lnc-par] { background: rgba(128, 128, 128, 0.07); }
#lnc-sheet p.tabla.compacta > :is(.lnc-cell, .lnc-covered) { font-size: 0.85em; padding: 0.1em 0.25em; }
#lnc-sheet p.tabla.juego { background-color: #000000; color: #ffffff; border-color: #00219b; }
#lnc-sheet p.tabla.juego:not(p.tabla + p.tabla) { border-top-color: #00219b; }
#lnc-sheet p.tabla.juego > :is(.lnc-cell, .lnc-covered) ~ :is(.lnc-cell, .lnc-covered) { border-left-color: #00219b; }
#lnc-sheet p.tabla.juego.cabecera { background-color: #001248; }
html { background: #ffffff; } body { margin: 24px 36px !important; }
""")

# Funciones de la hoja: estado para la cinta, órdenes de formato, limpieza al pegar y atajos de Word en español
SHEET_JS = DIFF_JS + r"""
(function () {
  var sheet = document.getElementById('lnc-sheet');
  // Lo quitado («Mostrar cambios») son nodos en la hoja: fuera antes de cada edición, que el deshacer de Chromium
  // no los vea; el repintado tras escribir los vuelve a poner
  var exec = document.execCommand.bind(document);
  document.execCommand = function () { lncClearDiff(sheet); return exec.apply(null, arguments); };
  sheet.addEventListener('beforeinput', function () { lncClearDiff(sheet); }, true);
  document.execCommand('defaultParagraphSeparator', false, 'p');
  document.execCommand('styleWithCSS', false, false);
  function block(node) {  // el párrafo (hijo de la hoja) donde está node
    while (node && node.parentNode !== sheet) node = node.parentNode;
    return node && node.nodeType === 1 ? node : null;
  }
  // Ilustración o separador pulsado: el cursor no entra en ellos (contenteditable=false), pero son el párrafo de ahora
  var picked = null;
  function here() {
    if (picked) return picked;
    var s = window.getSelection(); return s.rangeCount ? block(s.getRangeAt(0).startContainer) : null;
  }
  sheet.addEventListener('mousedown', function (e) {
    var t = e.target.nodeType === 1 ? e.target : e.target.parentElement, o = t && t.closest('.lnc-obj');
    picked = o && o.parentNode === sheet ? o : null;
    if (picked) { lnc.hereAt = index(picked); lnc.placeHere(false); }
  }, true);
  // Retroceso o Supr junto a una ilustración o un separador (o con él elegido): Chromium lo quitaba y además unía los
  // párrafos de alrededor (o borraba una letra del de abajo y lo dejaba); la hoja de Qt quita solo el objeto (el
  // sondeo recoge wants: «objeto atrás|delante N»)
  function objectKey(e, was) {
    if (e.ctrlKey || e.altKey || e.metaKey || (e.keyCode !== 8 && e.keyCode !== 46)) return;
    var s = getSelection(), back = e.keyCode === 8, obj = null;
    if (was) obj = was;
    else if (s.rangeCount) {
      var r = s.getRangeAt(0), b = block(r.startContainer);
      if (!r.collapsed && r.startContainer === sheet && r.endContainer === sheet && r.endOffset - r.startOffset === 1)
        obj = sheet.childNodes[r.startOffset];  // el objeto solo, elegido entero
      else if (b && b.classList.contains('lnc-obj') && block(r.endContainer) === b) obj = b;
      else if (r.collapsed && b) {
        var at = offset(b, r.startContainer, r.startOffset), near = back ? b.previousElementSibling : b.nextElementSibling;
        if ((back ? at === 0 : at === b.textContent.length) && near && near.classList.contains('lnc-obj')) obj = near;
      }
    }
    if (!obj || obj.nodeType !== 1 || !obj.classList.contains('lnc-obj') || obj.parentNode !== sheet) return;
    e.preventDefault();
    lnc.wanted = 'objeto ' + (back ? 'atrás ' : 'delante ') + keptIndex(obj);
  }
  sheet.addEventListener('keydown', function (e) { var was = picked; picked = null; objectKey(e, was); }, true);
  // Borde entre dos celdas de una fila arrastrado: los anchos los pone la hoja de Qt, con su deshacer (el sondeo recoge
  // wants: «anchos N a-b-…»). Solo filas de celdas sueltas: con unidas, las cajas no son las columnas
  var drag = null;
  function edgeAt(e) {
    var t = e.target.nodeType === 1 ? e.target : e.target.parentElement, row = t && t.closest('p.tabla');
    if (!row || row.parentNode !== sheet || row.hasAttribute('data-lnc-grid') || /(^|\s)unir-/.test(row.className)) return null;
    var cells = row.querySelectorAll(':scope > .lnc-cell');
    for (var i = 1; i < cells.length; i++)
      if (Math.abs(e.clientX - cells[i].getBoundingClientRect().left) <= 4) return {row: row, cells: cells, i: i};
    return null;
  }
  sheet.addEventListener('mousedown', function (e) {
    var edge = e.button === 0 && edgeAt(e);
    if (!edge) return;
    e.preventDefault(); e.stopPropagation();  // ni cursor ni selección en el texto
    drag = edge;
    Array.prototype.forEach.call(drag.cells, function (c) { c.style.flexGrow = c.getBoundingClientRect().width; });
  }, true);
  addEventListener('mousemove', function (e) {
    if (!drag) { sheet.style.cursor = edgeAt(e) ? 'col-resize' : ''; return; }
    var a = drag.cells[drag.i - 1], b = drag.cells[drag.i], ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
    var x = Math.min(Math.max(e.clientX, ra.left + 24), rb.right - 24);
    a.style.flexGrow = x - ra.left; b.style.flexGrow = rb.right - x;
    e.preventDefault();
  }, true);
  addEventListener('mouseup', function () {
    if (!drag) return;
    var widths = Array.prototype.map.call(drag.cells, function (c) { return c.getBoundingClientRect().width; });
    var total = widths.reduce(function (s, w) { return s + w; }, 0);
    lnc.wanted = 'anchos ' + keptIndex(drag.row) + ' ' + widths.map(function (w) { return (100 * w / total).toFixed(1); }).join('-');
    drag = null;
  }, true);
  function index(b) { return Array.prototype.indexOf.call(sheet.children, b); }
  // Hijos que realmente se vuelcan a la hoja de Qt (salta párrafos vacíos <p><br/></p> para no desfasar índices)
  function kept(b) {
    if (!b || b.nodeType !== 1) return false;
    if (b.getAttribute('data-token') || b.tagName.toLowerCase() === 'hr') return true;
    if (b.tagName.toLowerCase() === 'p' && b.classList.contains('tabla')) return true;
    // Como clean(): un salto de relleno se omite, pero un salto o span con atributos ocupa una línea.
    var h = lnc.inner(b).replace(/\sxmlns(?::\w+)?="[^"]*"/g, '').replace(/\sstyle=""/g, '')
      .replace(/<\/?font\b[^>]*>|<\/?(?:p|div|h[1-6]|li|blockquote)\b[^>]*>/gi, '');
    var spans = [];
    h = h.replace(/<(\/?)span(\b[^>]*)>/gi, function (tag, closing, attrs) {
      if (closing) return spans.pop() ? '' : tag;
      var plain = !attrs.replace(/\/$/, '').trim();
      if (!attrs.endsWith('/')) spans.push(plain);
      return plain ? '' : tag;
    });
    return !!h.replace(/&nbsp;|\u00a0/g, ' ').replace(/<br\s*\/?>\s*$/, '').trim();
  }
  function keptChildren() { return Array.prototype.filter.call(sheet.children, kept); }
  function keptIndex(b) {
    var n = 0;
    for (var i = 0; i < sheet.children.length; i++) {
      if (sheet.children[i] === b) return n;
      if (kept(sheet.children[i])) n++;
    }
    return n;
  }
  function offset(b, node, at) {  // posición de (node, at) en el texto de b
    var r = document.createRange(); r.setStart(b, 0); r.setEnd(node, at); return r.toString().length;
  }
  function spot(b, pos, start) {  // (nodo de texto, posición) del carácter pos de b; start: en el límite, el siguiente
    var w = document.createTreeWalker(b, NodeFilter.SHOW_TEXT), n, last = null, from = 0;
    while ((n = w.nextNode())) {
      if (pos < from + n.data.length || (!start && pos === from + n.data.length)) return [n, pos - from];
      from += n.data.length; last = n;
    }
    return last ? [last, last.data.length] : [b, 0];
  }
  function caret(b, a, z, c) {  // elige de a en b a z en c (o en b; o pone el cursor) y lo trae a la vista
    if (b && b.classList && b.classList.contains('lnc-obj') && (!c || c === b)) {
      picked = b; lnc.hereAt = index(b); lnc.placeHere(true); return;
    }
    picked = null;
    var p = spot(b, a, z !== undefined && (c || z !== a)), q = spot(c || b, z === undefined ? a : z), r = document.createRange();
    r.setStart(p[0], p[1]); r.setEnd(q[0], q[1]);
    sheet.focus(); var s = getSelection(); s.removeAllRanges(); s.addRange(r);
    (p[0].nodeType === 3 ? p[0].parentElement : b).scrollIntoView({block: 'center'});
  }
  // Una ilustración no se arrastra: ni a otro programa ni a otro sitio del capítulo (tampoco dentro de lo elegido)
  sheet.addEventListener('dragstart', function (e) {
    var t = e.target.nodeType === 1 ? e.target : e.target.parentElement, s = getSelection();
    var objs = sheet.querySelectorAll('.lnc-obj');
    for (var i = 0; i < objs.length; i++)
      if ((t && objs[i].contains(t)) || (s.rangeCount && s.getRangeAt(0).intersectsNode(objs[i]))) { e.preventDefault(); return; }
  });
  // Intro: Chromium copia el párrafo con su id; el nuevo no puede llevarlo
  sheet.addEventListener('input', function () {
    lnc.dirty = true;  // palabras nuevas que revisar
    console.log('lnc-paint');  // Qt repinta marcas tras 300 ms (setTimeout no corre con JavascriptEnabled=False)
    var seen = Object.create(null);
    Array.prototype.forEach.call(sheet.querySelectorAll('[id]'), function (el) {
      if (seen[el.id]) el.removeAttribute('id'); else seen[el.id] = true;
    });
    wrapLoose();
    // Cada vuelta a un párrafo tras escribir en otro es otro cambio («Todos los cambios»): cómo quedó el de antes,
    // ahora, que la hoja de Qt lo recibe de golpe con lo demás y ya no sabe el orden (lnc.takeEdits)
    var b = here();
    if (!b) return;
    if (lnc.typing && lnc.typing !== b && lnc.typing.isConnected)
      lnc.ends.push({el: lnc.typing, item: lncItem(lnc.typing)});
    lnc.typing = b;
    if (!lnc.firstEl) lnc.firstEl = b;
  });
  // Texto o letra suelta entre los párrafos (Chromium la deja al borrar o pegar): a su propio párrafo al momento, para
  // que cada hijo de la hoja sea un párrafo (los índices casan con la hoja de Qt) y nada quede fuera del volcado
  function wrapLoose() {
    var run = [], sel = getSelection(), node = sel.anchorNode, at = sel.anchorOffset;
    function blank(n) { return n.nodeType === 3 && !n.data.trim(); }  // el salto de línea entre párrafos
    function flush() {
      while (run.length && blank(run[0])) run.shift();
      while (run.length && blank(run[run.length - 1])) run.pop();
      if (run.length) {
        var p = document.createElement('p');
        sheet.insertBefore(p, run[0]);
        run.forEach(function (n) { p.appendChild(n); });
      }
      run = [];
    }
    Array.prototype.slice.call(sheet.childNodes).forEach(function (n) {
      if (n.nodeType === 3 || (n.nodeType === 1 && INLINE.test(n.tagName))) run.push(n); else flush();
    });
    flush();
    if (node && node.isConnected && (sel.anchorNode !== node || sel.anchorOffset !== at)) sel.collapse(node, at);
  }
  function lncItem(b) {  // un párrafo como lo vuelca lnc.dump: {tag, attrs, html, token}
    var attrs = {};
    Array.prototype.forEach.call(b.attributes, function (a) { attrs[a.name] = a.value; });
    return {tag: b.tagName.toLowerCase(), attrs: attrs, html: lnc.inner(b), token: b.getAttribute('data-token') || ''};
  }
  var INLINE = /^(a|abbr|b|br|cite|code|em|font|i|img|kbd|mark|q|rp|rt|ruby|s|samp|small|span|strike|strong|sub|sup|u|var)$/i;
  var TOKEN_RE = /^(?:<(?:izquierda|derecha|justificado|center)>)?\[(Ilustración \d+|Separador (?:\d+|[0-9a-f]{16}\.\w+)|Imagen [0-9a-f]{16}\.\w+)\]$/;
  function escaped(text) { return text.replace(/[<&>]/g, function (m) { return {'<':'&lt;','&':'&amp;','>':'&gt;'}[m]; }); }
  sheet.addEventListener('paste', function (e) {
    e.preventDefault();
    var data = e.clipboardData, htmlText = data.getData('text/html'), plainText = data.getData('text/plain');
    function pasteTable() {
      lnc.pasted = JSON.stringify({clip: {html: htmlText, text: plainText}});
      lnc.wanted = 'paste';
    }
    var paras = [[]], objects = 0;
    function cur() { return paras[paras.length - 1]; }
    function cut() { if (!Array.isArray(cur()) || cur().length) paras.push([]); }
    if (htmlText) {
      // Parser HTML aparte: la hoja es XHTML y box.innerHTML lanzaba SyntaxError con HTML5 del portapapeles
      var box = new DOMParser().parseFromString(htmlText.replace(/<!--[\s\S]*?-->/g, ''), 'text/html').body;
      if (box.querySelector('table')) { pasteTable(); return; }
      (function walk(n) {
        Array.prototype.forEach.call(n.childNodes, function (c) {
          if (c.nodeType === 3) { cur().push(escaped(c.data.replace(/\r?\n/g, ' '))); return; }
          if (c.nodeType !== 1) return;
          var tag = c.tagName.toLowerCase(), keep = {i: 'i', em: 'i', b: 'b', strong: 'b'}[tag];
          var tok = c.classList && c.classList.contains('lnc-obj') ? (c.getAttribute('data-token') || '').trim() : '';
          if (tok && TOKEN_RE.test(tok)) { cut(); paras.push({token: tok}); objects++; return; }
          var bold = /bold|[6-9]00/.test(c.style ? c.style.fontWeight : ''), italic = c.style && c.style.fontStyle === 'italic';
          if (tag === 'a' && /^https?:/.test(c.getAttribute('href') || '')) {
            cur().push('<a href="' + escaped(c.getAttribute('href')).replace(/"/g, '&quot;') + '">');
            walk(c); cur().push('</a>'); return;
          }
          if (tag === 'br') { cur().push('<br/>'); return; }
          if (keep || bold || italic) { var t = keep || (bold ? 'b' : 'i'); cur().push('<' + t + '>'); walk(c); cur().push('</' + t + '>'); return; }
          var block = /^(p|div|h[1-6]|li|blockquote|figure)$/.test(tag);
          if (block) cut();
          walk(c);
          if (block) cut();
        });
      })(box);
    } else {
      var rows = plainText.split(/\r\n?|\n/).filter(function (line) { return line.trim() || line.includes('\t'); });
      if (rows.length && rows.every(function (line) { return line.includes('\t'); })) { pasteTable(); return; }
      plainText.split(/\r?\n/).forEach(function (line) { cut(); cur().push(escaped(line)); });
    }
    var items = paras.filter(function (p) { return !Array.isArray(p) || p.join('').replace(/<[^>]*>/g, '').trim(); });
    if (items.length > 1 || objects) {
      // varios párrafos o una ilustración: insertHTML los dejaba sueltos fuera de los párrafos (o los quitaba) y se
      // perdían al volcar; se pegan en la hoja de Qt, que los hace párrafos, y vuelven a la web (el sondeo: wants)
      lnc.pasted = JSON.stringify(items.map(function (p) { return Array.isArray(p) ? {html: p.join('')} : p; }));
      lnc.wanted = 'paste';
    } else if (items.length && htmlText) {
      document.execCommand('insertHTML', false, items[0].join(''));
    } else if (items.length) {
      document.execCommand('insertText', false, plainText.split(/\r?\n/).filter(function (l) {
        return l.trim(); })[0]);
    }
  });
  var keys = {78: 'bold', 66: 'bold', 75: 'italic', 73: 'italic', 83: 'underline'};  // N, B, K, I, S (Word en español)
  sheet.addEventListener('keydown', function (e) {
    if (e.ctrlKey && !e.altKey && !e.shiftKey && (e.keyCode === 90 || e.keyCode === 89)) {  // Ctrl+Z, Ctrl+Y
      var redo = e.keyCode === 89;
      if (!document.queryCommandEnabled(redo ? 'redo' : 'undo')) { e.preventDefault(); lnc.wanted = redo ? 'redo' : 'undo'; }
    }
    else if (e.ctrlKey && e.altKey && !e.shiftKey && e.keyCode === 86 && !e.getModifierState('AltGraph')) {
      e.preventDefault(); lnc.wanted = 'paste_plain';
    }
    else if (e.ctrlKey && !e.altKey && !e.shiftKey && keys[e.keyCode]) { e.preventDefault(); document.execCommand(keys[e.keyCode]); }
  });
  window.lnc = {
    state: function () {
      var b = here(), align = b ? (b.classList.contains('img-justify') ? 'justify' : getComputedStyle(b).textAlign) : '', s = getSelection();
      var at = s.rangeCount ? s.getRangeAt(0).startContainer : null;
      at = at && at.nodeType === 3 ? at.parentElement : at;
      return JSON.stringify({bold: document.queryCommandState('bold'), italic: document.queryCommandState('italic'),
              underline: document.queryCommandState('underline'), strike: document.queryCommandState('strikeThrough'),
              sup: document.queryCommandState('superscript'), sub: document.queryCommandState('subscript'),
              tag: b ? b.tagName.toLowerCase() : '', align: align === 'start' ? 'left' : align,
              indent: b ? getComputedStyle(b).textIndent : '', i: b ? index(b) : -1, home: b ? lnc.homeOf(b) : -1,
              sc: !!(at && at.closest('small.sc')), frame: !!(b && b.closest('.marco')), table: !!(b && b.classList.contains('tabla')),
              mono: !!(at && at.closest('code, tt, kbd, samp, [style*="lnc-mono"]')),
              // el párrafo del cursor, para la barra de «Mostrar cambios»: su texto, si cambió y si es nuevo
              text: b ? b.textContent : '', edited: !!(b && lnc.orig && lnc.edited(b)),
              fresh: !!(b && lnc.orig && !lnc.orig.has(b)), obj: !!(b && b.classList.contains('lnc-obj')),
              dirty: lnc.changedAny(), canUndo: document.queryCommandEnabled('undo'),
              canRedo: document.queryCommandEnabled('redo'),
              wants: lnc.take()});  // un objeto no llega a Python: JSON
    },
    // Ctrl+Z (o Ctrl+Y) sin nada que deshacer en Chromium: lo hecho por la hoja de Qt (versalitas, recuadro…) se
    // deshace allí; el sondeo lo recoge
    wanted: '',
    take: function () { var w = lnc.wanted; lnc.wanted = ''; return w; },
    // vueltas de párrafo desde la última vez, con su n.º en la hoja de Qt: el primero escrito, cómo quedó cada uno al
    // pasar a otro y el de ahora; -1, ninguno
    typing: null, firstEl: null, ends: [],
    takeEdits: function () {
      function at(b) { return b && b.isConnected ? keptIndex(b) : -1; }
      var out = {first: at(lnc.firstEl), last: at(lnc.typing),
                 ends: lnc.ends.filter(function (e) { return e.el.isConnected; })
                               .map(function (e) { return {line: keptIndex(e.el), item: e.item}; })};
      lnc.firstEl = null; lnc.ends = [];
      return JSON.stringify(out);
    },
    pasted: '',  // lo pegado que va a Qt: {clip} o [{html} o {token}] en JSON
    takePasted: function () { var p = lnc.pasted; lnc.pasted = ''; return p; },
    undo: function (redo) {
      var name = redo ? 'redo' : 'undo';
      if (!document.queryCommandEnabled(name)) return false;
      sheet.focus(); document.execCommand(name); return true;
    },
    // Dónde estaba cada párrafo al cargar (o al volcar a la hoja de Qt): la hoja de Qt sigue con esas líneas, y así
    // el panel del original y el de navegación encuentran su párrafo aunque se haya escrito uno nuevo antes
    // La hoja de Qt cambió y aquí solo se mira: cada [i, j, [html…]] cambia los párrafos de i a j (sin j) por esos,
    // sin recargar la página (tardaba segundos y volvía arriba). Llegan de atrás adelante. false: no se pudo
    splice: function (ops) {
      lncClearDiff(sheet);
      try {
        ops.forEach(function (op) {
          var kids = sheet.children, after = kids[op[1]] || null;
          for (var k = op[1] - 1; k >= op[0]; k--) kids[k].remove();
          if (!op[2].length) return;
          var r = document.createRange();
          r.selectNodeContents(sheet);
          var frag = r.createContextualFragment(op[2].join(''));
          Array.prototype.forEach.call(frag.children, function (e) { if (lnc.orig) lnc.orig.set(e, lnc.sig(e)); });
          sheet.insertBefore(frag, after);
        });
      } catch (e) { return false; }
      lnc.count = sheet.children.length;
      lnc.rehome();
      lnc.paint();
      return lnc.dump();
    },
    rehome: function () {
      lnc.home = new WeakMap();
      var n = 0;
      Array.prototype.forEach.call(sheet.children, function (b) { if (kept(b)) lnc.home.set(b, n++); });
    },
    homeOf: function (b) { while (b && !lnc.home.has(b)) b = b.previousElementSibling; return b ? lnc.home.get(b) : 0; },
    goHome: function (n) {  // el cursor al principio del párrafo que estaba en el sitio n
      var t = Array.prototype.find.call(sheet.children, function (b) { return lnc.home.has(b) && lnc.home.get(b) >= n; });
      t = t || sheet.lastElementChild;
      if (t) caret(t, 0);
    },
    changedAny: function () {  // ¿algo distinto de lo cargado? (cancelar pregunta)
      if (!lnc.orig) return false;
      return sheet.children.length !== lnc.count || Array.prototype.some.call(sheet.children, function (b) {
        return !b.classList.contains('lnc-obj') && lnc.edited(b); });
    },
    // Buscar: el texto de cada párrafo y lo elegido; Python busca con su expresión y elige el resultado
    texts: function () {
      var s = getSelection(), at = [-1, 0, 0];
      if (s.rangeCount) {
        var r = s.getRangeAt(0), b = block(r.startContainer);
        var c = block(r.endContainer), to = null;
        if (b) { var a = offset(b, r.startContainer, r.startOffset);
                 at = [index(b), a, c === b ? offset(b, r.endContainer, r.endOffset) : a];
                 if (c && c !== b) to = [index(c), offset(c, r.endContainer, r.endOffset)]; }  // varios párrafos
      }
      // lines: índice efectivo en la hoja de Qt de cada hijo (saltando párrafos vacíos que dump descarta)
      var lines = [], n = 0;
      var texts = Array.prototype.map.call(sheet.children, function (b) {
        if (kept(b)) { lines.push(n++); } else { lines.push(n); }
        return b.classList.contains('lnc-obj') ? '' : b.textContent;
      });
      return JSON.stringify({texts: texts, at: at, to: to, lines: lines});
    },
    outline: function () {  // el panel de navegación: títulos, párrafos cambiados y avisos pintados, [número, texto]
      var out = {titles: [], changed: [], issues: []};
      Array.prototype.forEach.call(sheet.children, function (b, i) {
        if (b.classList.contains('lnc-obj')) return;
        if (/^h[1-6]$/i.test(b.tagName)) out.titles.push([i, b.textContent]);  // XHTML: en minúsculas
        if (lnc.edited(b)) out.changed.push([i, b.textContent]);
      });
      (lnc.found || []).forEach(function (f) {
        var b = block(f.range.startContainer); if (b) out.issues.push([index(b), b.textContent, f.id]);
      });
      return JSON.stringify(out);
    },
    select: function (i, a, z, j) {  // de a en el párrafo i a z en el j (o en el i)
      var b = sheet.children[i], c = j === undefined || j === null ? b : sheet.children[j];
      if (b && c) caret(b, a, z, c); return !!b;
    },
    replaceSel: function (text) { sheet.focus(); document.execCommand('insertText', false, text); },
    wrap: function (a, b) { sheet.focus(); document.execCommand('insertText', false, a + window.getSelection().toString() + b); },
    // Leer en voz alta: el párrafo i (o el del cursor, con -1) o el siguiente con texto, de fondo y con el cursor
    readAt: function (i, color) {
      if (i < 0) { var h = here(); i = h ? index(h) : 0; }
      while (i < sheet.children.length && (sheet.children[i].classList.contains('lnc-obj')
                                           || !sheet.children[i].textContent.trim())) i++;
      lnc.reading = sheet.children[i] || null;
      var css = document.getElementById('lnc-read') || document.head.appendChild(document.createElement('style'));
      css.id = 'lnc-read'; css.textContent = '::highlight(lnc-reading){background-color: ' + color + ';}';
      lnc.paint();
      if (!lnc.reading) return '';
      caret(lnc.reading, 0);
      return JSON.stringify({i: i, text: lnc.reading.innerText});
    },
    stopReading: function () { lnc.reading = null; lnc.paint(); },
    cmd: function (name, value) { sheet.focus(); document.execCommand('styleWithCSS', false, false); document.execCommand(name, false, value || null); },
    align: function (how, toggle) {  // alineación del párrafo en el deshacer de Chromium (títulos y objetos no)
      var b = here();
      if (!b || b.classList.contains('lnc-obj') || /^h[1-6]$/i.test(b.tagName)) return '';
      var cur = getComputedStyle(b).textAlign;
      if (cur === 'start') cur = 'left';
      var target = (toggle && cur === how) ? 'left' : (how || 'left');
      var cmd = {left: 'justifyLeft', center: 'justifyCenter', right: 'justifyRight', justify: 'justifyFull'}[target];
      if (!cmd) return '';
      sheet.focus();
      document.execCommand(cmd, false, null);
      return lnc.dump();
    },
    // «Salir del recuadro»: párrafo normal vacío bajo el último del recuadro, con el cursor dentro. Aquí y no en la
    // hoja de Qt: al recargar, la web no pinta párrafos vacíos y el cursor caía en el de debajo
    exitFrame: function () {
      var b = here();
      if (!b || !b.classList.contains('marco')) return false;
      var key = function (p) {
        return p && p.classList.contains('marco') ? Array.from(p.classList).filter(function (c) {
          return c !== 'center' && c !== 'right'; }).sort().join(' ') : null;
      };
      var mine = key(b);
      while (b.nextElementSibling && key(b.nextElementSibling) === mine) b = b.nextElementSibling;
      sheet.focus();
      var r = document.createRange(); r.selectNodeContents(b); r.collapse(false);
      var s = getSelection(); s.removeAllRanges(); s.addRange(r);
      document.execCommand('insertParagraph');
      var p = here();
      if (p && p !== b) { p.removeAttribute('class'); p.removeAttribute('style'); }
      return !!p && p !== b;
    },
    css: function (name, value) {  // color o letra: un <span style>
      sheet.focus(); document.execCommand('styleWithCSS', false, true); document.execCommand(name, false, value);
      document.execCommand('styleWithCSS', false, false);
    },
    // Monoespaciada en el deshacer de Chromium: insertHTML quita un <code> que lo ocupa todo, así que va con una
    // letra falsa (websheet.MONO_FONT) que el volcado vuelve <code>
    mono: function () {
      var s = getSelection(), r = s.rangeCount ? s.getRangeAt(0) : null;
      if (!r || r.collapsed) return 'sheet';  // sin elegir: el formato para lo que se escriba, en la hoja de Qt
      if (block(r.startContainer) !== block(r.endContainer)) return 'sheet';  // varios párrafos: la hoja de Qt
      lnc.css('fontName', 'lnc-mono');
      return '';
    },
    size: function (em) {  // tamaño en em: Chromium solo sabe 1-7; se marca con una letra falsa y se cambia
      sheet.focus(); document.execCommand('styleWithCSS', false, true);
      document.execCommand('fontName', false, 'lnc-size-' + em);
      document.execCommand('styleWithCSS', false, false);
      Array.prototype.forEach.call(sheet.querySelectorAll('[style*="lnc-size-"], font[face^="lnc-size-"]'), function (el) {
        var m = /lnc-size-([\d.]+)/.exec(el.getAttribute('style') || el.getAttribute('face'));
        el.style.removeProperty('font-family'); el.removeAttribute('face');
        if (m && m[1] !== '1') el.style.fontSize = m[1] + 'em';
        if (!el.getAttribute('style')) el.removeAttribute('style');
      });
    },
    // Marcas (ortografía, avisos, cambios): resaltados de CSS, que no tocan el HTML del libro
    marks: {spell: new Set(), issues: [], changed: new Set(), show: false, colors: {}},
    setMarks: function (data) {
      var m = lnc.marks, d = JSON.parse(data), live = keptChildren();
      m.spell = new Set(d.spell); m.show = d.show; m.colors = d.colors;
      // referencias de nodo DOM (no índices): insertar párrafos con Intro no desplaza avisos ni borrados
      m.issues = (d.issues || []).map(function (it) {
        return {id: it.id, el: live[it.i] || null, text: it.text, at: it.at, level: it.level};
      });
      m.changed = new Set(d.changed.map(function (i) { return live[i]; }).filter(Boolean));
      m.gone = (d.gone || []).map(function (g) {
        return [live[g[0]] || null, g[1], live[g[2]] || null, g[3], g[4] || '', g[5] || ''];
      });
      m.formats = (d.formats || []).map(function (f) { return [live[f[0]] || null, f[1], f[2]]; });
      // el texto de antes de cada párrafo, por su sitio al cargar (null: nuevo), para pintar lo puesto y lo quitado
      m.before = new Map();
      (d.before || []).forEach(function (t, i) { if (live[i]) m.before.set(live[i], lncText(t)); });
      var css = document.getElementById('lnc-marks') || document.head.appendChild(document.createElement('style'));
      css.id = 'lnc-marks';
      css.textContent = d.del_css + '::highlight(lnc-spell){text-decoration: underline wavy ' + d.colors.spell + ';}' +
        '::highlight(lnc-change){background-color: ' + d.colors.change + ';}' +
        d.levels.map(function (c, n) { return '::highlight(lnc-issue-' + n + '){text-decoration: underline wavy ' + c + ';}'; }).join('');
      if (!lnc.orig) {  // cómo era cada párrafo al cargar: el que cambia pierde sus avisos y es un cambio
        lnc.orig = new WeakMap();
        Array.prototype.forEach.call(sheet.children, function (b) { lnc.orig.set(b, lnc.sig(b)); });
        lnc.count = sheet.children.length;
      }
      lnc.paint();
    },
    setChanges: function (changed, before, gone, formats) {  // solo «Mostrar cambios» (en vivo): como setMarks
      var m = lnc.marks, live = keptChildren();
      m.gone = (gone || []).map(function (g) {
        return [live[g[0]] || null, g[1], live[g[2]] || null, g[3], g[4] || '', g[5] || ''];
      });
      m.formats = (formats || []).map(function (f) { return [live[f[0]] || null, f[1], f[2]]; });
      m.changed = new Set(changed.map(function (i) { return live[i]; }).filter(Boolean));
      m.before = new Map();
      before.forEach(function (t, i) { if (live[i]) m.before.set(live[i], lncText(t)); });
      lnc.paint();
    },
    setSpell: function (words) { lnc.marks.spell = new Set(JSON.parse(words)); lnc.paint(); },
    showChanges: function (on) { lnc.marks.show = on; lnc.paint(); },
    sig: function (b) { return b.tagName.toLowerCase() + '|' + (b.getAttribute('class') || '') + '|' + (b.getAttribute('style') || '') + '|' + lnc.inner(b); },
    edited: function (b) { return lnc.marks.changed.has(b) || !lnc.orig || !lnc.orig.has(b) || lnc.orig.get(b) !== lnc.sig(b); },
    // el HTML del párrafo sin las marcas de lo quitado (en XHTML, con xmlns y quizá como <span …/>)
    inner: function (b) { return b.innerHTML.replace(/<span\b[^>]*\bclass="lnc-del"[^>]*?(?:\/>|><\/span>)/g, ''); },
    ranges: function (b, text, near) {  // Range de text en el párrafo b, la aparición más cercana a near
      var nodes = [], all = '', w = document.createTreeWalker(b, NodeFilter.SHOW_TEXT), n;
      while ((n = w.nextNode())) { nodes.push([n, all.length]); all += n.data; }
      var best = -1, at = all.indexOf(text);
      while (at >= 0) { if (best < 0 || Math.abs(at - near) < Math.abs(best - near)) best = at; at = all.indexOf(text, at + 1); }
      if (best < 0 || !text) return null;
      function point(pos) { for (var i = nodes.length - 1; i >= 0; i--) if (pos >= nodes[i][1]) return [nodes[i][0], pos - nodes[i][1]]; return null; }
      var a = point(best), z = point(best + text.length), r = document.createRange();
      if (!a || !z) return null;
      r.setStart(a[0], a[1]); r.setEnd(z[0], Math.min(z[1], z[0].data.length));
      return r;
    },
    paint: function () {
      if (!window.CSS || !CSS.highlights) return;
      var m = lnc.marks, spell = new Highlight(), change = new Highlight(), levels = {};
      lnc.found = [];  // [{id, range}] de los avisos pintados: para el clic derecho y F8
      lncClearDiff(sheet);
      var own = ['data-lnc-above', 'data-lnc-below', 'data-lnc-ga', 'data-lnc-gb', 'data-lnc-added'];
      Array.prototype.forEach.call(sheet.querySelectorAll(own.map(function (a) { return '[' + a + ']'; }).join(',')),
        function (b) { own.forEach(function (a) { b.removeAttribute(a); }); });
      var pictures = '';  // lo quitado con ilustraciones: su content (con las imágenes) en una regla por párrafo
      // [nodo de debajo, quitado encima, nodo de arriba, debajo (, content de encima, de debajo)]
      if (m.show) (m.gone || []).forEach(function (g, k) {
        var up = g[0] && g[0].isConnected ? g[0] : null, down = g[2] && g[2].isConnected ? g[2] : null;
        if (g[1] && up) up.setAttribute('data-lnc-above', g[1]);
        if (g[3] && down) down.setAttribute('data-lnc-below', g[3]);
        // con los dos atributos: gana a [data-lnc-above]::before sin depender del orden de los <style>. La imagen ya
        // lleva su fondo: sin el del texto ni el hueco de la línea base (font-size 0)
        var look = 'background:none;padding:0;font-size:0;line-height:0;';
        if (g[4] && up) {
          up.setAttribute('data-lnc-ga', k);
          pictures += '[data-lnc-above][data-lnc-ga="' + k + '"]::before{content:' + g[4] + ';' + look + 'margin-bottom:4px;}';
        }
        if (g[5] && down) {
          down.setAttribute('data-lnc-gb', k);
          pictures += '[data-lnc-below][data-lnc-gb="' + k + '"]::after{content:' + g[5] + ';' + look + 'margin-top:4px;}';
        }
      });
      if (m.show) m.changed.forEach(function (b) { if (b && b.isConnected && b.classList.contains('lnc-obj')) b.setAttribute('data-lnc-added', ''); });
      var rules = document.getElementById('lnc-gone') || document.head.appendChild(document.createElement('style'));
      rules.id = 'lnc-gone';
      rules.textContent = pictures;
      if (m.show) {  // grupos: un párrafo con su texto de antes y los nuevos que lo siguen (Intro), comparados juntos
        var groups = [], group = null;
        Array.prototype.forEach.call(sheet.children, function (b) {
          if (b.classList.contains('lnc-obj')) { group = null; return; }
          var before = m.before ? m.before.get(b) : undefined;
          if (typeof before === 'string' || !group) groups.push(group = {before: typeof before === 'string' ? before : null, els: []});
          group.els.push(b);
        });
        groups.forEach(function (g) {
          if (g.els.some(lnc.edited)) lncPaintGroup(g.els, g.before).forEach(function (r) { change.add(r); });
        });
        (m.formats || []).forEach(function (f) {  // [nodo de párrafo, desde, cuántas letras]: otro formato, mismo texto
          var b = f[0] && f[0].isConnected ? f[0] : null;
          if (!b) return;
          var w = document.createTreeWalker(b, NodeFilter.SHOW_TEXT), n, from = 0, a = null, z = null;
          while ((n = w.nextNode())) {
            if (!a && f[1] < from + n.data.length) a = [n, f[1] - from];
            if (f[1] + f[2] <= from + n.data.length) { z = [n, f[1] + f[2] - from]; break; }
            from += n.data.length;
          }
          if (a && z) { var r = document.createRange(); r.setStart(a[0], a[1]); r.setEnd(z[0], z[1]); change.add(r); }
        });
      }
      Array.prototype.forEach.call(sheet.children, function (b, i) {
        if (b.classList.contains('lnc-obj')) return;
        if (m.spell.size) {
          var w = document.createTreeWalker(b, NodeFilter.SHOW_TEXT), n, re = /[\p{L}\p{M}]+/gu, k;
          while ((n = w.nextNode())) {
            if (n.parentElement && n.parentElement.closest('rt, rp')) continue;
            re.lastIndex = 0;
            while ((k = re.exec(n.data))) if (m.spell.has(k[0].toLowerCase())) {
              var s = document.createRange(); s.setStart(n, k.index); s.setEnd(n, k.index + k[0].length); spell.add(s);
            }
          }
        }
      });
      m.issues.forEach(function (it) {
        var b = it.el && it.el.isConnected ? it.el : null;
        if (!b || lnc.edited(b)) return;
        var r = lnc.ranges(b, it.text, it.at);
        if (!r) return;
        (levels[it.level] = levels[it.level] || new Highlight()).add(r);
        lnc.found.push({id: it.id, range: r});
      });
      CSS.highlights.clear();
      CSS.highlights.set('lnc-spell', spell);
      CSS.highlights.set('lnc-change', change);
      Object.keys(levels).forEach(function (n) { CSS.highlights.set('lnc-issue-' + n, levels[n]); });
      if (lnc.reading && lnc.reading.isConnected) {
        var read = document.createRange(); read.selectNodeContents(lnc.reading); CSS.highlights.set('lnc-reading', new Highlight(read));
      }
      // Los bloques ::before/::after de «Mostrar cambios» desplazan el texto: recolocar la banda del cursor
      lnc.placeHere(false);
    },
    at: function (x, y) {  // lo que hay en el punto del clic derecho: palabra y avisos
      var out = {word: '', issues: []};
      // Sobre una ilustración o separador (contenteditable=false), caretRangeFromPoint suele caer en #lnc-sheet
      var hit = document.elementFromPoint(x, y), obj = hit && hit.closest && hit.closest('.lnc-obj');
      if (obj && obj.parentNode === sheet) {
        picked = obj; lnc.hereAt = index(obj); lnc.placeHere(false);
        out.home = lnc.homeOf(obj); out.edited = lnc.edited(obj); out.token = obj.getAttribute('data-token') || '';
        return JSON.stringify(out);
      }
      var r = document.caretRangeFromPoint(x, y);
      if (!r) return JSON.stringify(out);
      var n = r.startContainer, o = r.startOffset;
      if (n.nodeType === 3) {
        var a = o, z = o, t = n.data, letter = /[\p{L}\p{M}]/u;
        while (a > 0 && letter.test(t[a - 1])) a--;
        while (z < t.length && letter.test(t[z])) z++;
        out.word = t.slice(a, z);
        lnc.wordRange = document.createRange(); lnc.wordRange.setStart(n, a); lnc.wordRange.setEnd(n, z);
      }
      (lnc.found || []).forEach(function (f) {
        try { if (f.range.isPointInRange(n, o)) out.issues.push(f.id); } catch (e) {}
      });
      var el = n.nodeType === 3 ? n.parentElement : n;  // en un furigana: editarlo o quitarlo desde el menú
      out.ruby = !!(el && el.closest && el.closest('ruby'));
      // el párrafo (su sitio en la hoja de Qt), si cambió y su marca (ilustración); como Word, el clic fuera de lo
      // elegido pone ahí el cursor: lo que se haga desde el menú es sobre ese punto
      var b = block(n), s = getSelection();
      if (b) { out.home = lnc.homeOf(b); out.edited = lnc.edited(b); out.token = b.getAttribute('data-token') || ''; }
      if (b && !(s.rangeCount && !s.isCollapsed && s.getRangeAt(0).isPointInRange(n, o))) {
        var c = document.createRange(); c.setStart(n, o); c.collapse(true); s.removeAllRanges(); s.addRange(c);
      }
      return JSON.stringify(out);
    },
    replaceWord: function (text) {  // la palabra del último clic derecho
      if (!lnc.wordRange) return;
      var s = getSelection(); s.removeAllRanges(); s.addRange(lnc.wordRange);
      document.execCommand('insertText', false, text);
    },
    next: function (kind) {  // F7 (cambio) o F8 (aviso) siguiente tras el cursor; false si no hay más en el capítulo
      var s = getSelection(), here = s.rangeCount ? s.getRangeAt(0) : null, target = null;
      var items = kind === 'issue' ? (lnc.found || []).map(function (f) { return f.range; }) :
        Array.prototype.filter.call(sheet.children, function (b) { return !b.classList.contains('lnc-obj') && lnc.edited(b); })
          .map(function (b) { var r = document.createRange(); r.selectNodeContents(b); return r; });
      items.sort(function (a, b) { return a.compareBoundaryPoints(Range.START_TO_START, b); });
      for (var i = 0; i < items.length; i++) {
        if (!here || items[i].compareBoundaryPoints(Range.START_TO_END, here) > 0) { target = items[i]; break; }
      }
      if (!target) return false;
      var c = document.createRange(); c.setStart(target.startContainer, target.startOffset); c.collapse(true);
      s.removeAllRanges(); s.addRange(c);
      (target.startContainer.parentElement || sheet).scrollIntoView({block: 'center'});
      return true;
    },
    // El párrafo del cursor con la banda de la hoja de Qt: un div fuera de la hoja, detrás del texto (el HTML de la
    // hoja no cambia). Lo pone el cursor al moverse aquí, o here(n) cuando se escribe en la otra hoja
    here: function (n, scroll, color, cell) {
      lnc.hereAt = n;
      lnc.hereCell = cell === undefined ? -1 : cell;
      if (color) lnc.hereColor = color;
      lnc.placeHere(scroll);
    },
    placeHere: function (scroll) {
      // en <html> y medido desde él: el CSS del libro puede dar posición o margen al <body>, y la banda bajaba
      var root = document.documentElement, mark = document.getElementById('lnc-here');
      if (!mark) { mark = document.createElement('div'); mark.id = 'lnc-here'; root.appendChild(mark); }
      root.style.position = 'relative';
      var b = lnc.hereAt === undefined ? null : sheet.children[lnc.hereAt];
      if (!b) { mark.style.display = 'none'; return; }
      var r = b.getBoundingClientRect(), s = sheet.getBoundingClientRect(), o = root.getBoundingClientRect();
      // fila de tabla: solo la celda del cursor (la hoja de Qt hace igual)
      var cell = b.classList.contains('tabla') ? b.querySelectorAll('.lnc-cell')[lnc.hereCell] : null;
      var box = cell ? cell.getBoundingClientRect() : null;
      var x = box ? box.left : s.left - 10, w = box ? box.width : s.width + 20, pad = box ? 0 : 3;
      mark.style.cssText = 'position:absolute;pointer-events:none;z-index:0;border-radius:' + (box ? 0 : 4) +
        'px;background:' + (lnc.hereColor || 'rgba(31,111,209,0.1)') + ';left:' + (x - o.left) + 'px;top:' +
        (r.top - o.top - pad) + 'px;width:' + w + 'px;height:' + (r.height + 2 * pad) + 'px';
      var d = mark.getBoundingClientRect();  // donde quedó de verdad: se corrige lo que desplace su contenedor
      mark.style.top = (parseFloat(mark.style.top) + r.top - pad - d.top) + 'px';
      mark.style.left = (parseFloat(mark.style.left) + x - d.left) + 'px';
      if (scroll) b.scrollIntoView({block: 'center'});
    },
    takeText: function () { var t = lnc.dirty ? sheet.innerText : ''; lnc.dirty = false; return t; },
    dump: function () {  // [{tag, attrs, html, token}] de cada párrafo, en orden
      // texto o letra suelta entre los párrafos (Chromium la deja ahí al pegar o borrar): un párrafo más; solo los
      // párrafos se volcaban y eso se perdía al aceptar
      var out = [], loose = '';
      function flush() { if (loose.replace(/<[^>]*>/g, '').trim()) out.push({tag: 'p', attrs: {}, html: loose, token: ''}); loose = ''; }
      Array.prototype.forEach.call(sheet.childNodes, function (b) {
        if (b.nodeType === 3) { loose += escaped(b.data); return; }
        if (b.nodeType !== 1) return;
        if (INLINE.test(b.tagName)) { loose += b.outerHTML; return; }
        flush();
        out.push(lncItem(b));
      });
      flush();
      return JSON.stringify(out);
    }
  };
  lnc.rehome();
  document.addEventListener('selectionchange', function () {
    var b = here();
    if (!b) return;
    var s = window.getSelection(), at = s.rangeCount ? s.getRangeAt(0).startContainer : null;
    var c = at && (at.nodeType === 1 ? at : at.parentElement).closest('.lnc-cell');
    lnc.hereCell = c ? Array.prototype.indexOf.call(b.querySelectorAll('.lnc-cell'), c) : -1;
    lnc.hereAt = index(b); lnc.placeHere(false);
  });
  sheet.addEventListener('input', function () { lnc.placeHere(false); });
  addEventListener('resize', function () { lnc.placeHere(false); });
  try { new ResizeObserver(function () { lnc.placeHere(false); }).observe(sheet); } catch (e) {}
  if (document.fonts) document.fonts.ready.then(function () { lnc.placeHere(false); });
  addEventListener('load', function () { lnc.placeHere(false); });
  return window.lnc.dump();
})()
"""
