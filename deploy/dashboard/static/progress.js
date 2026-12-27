/* Dec 20: the progress lines of the Clinic computer tab ("Send details to Profound") and the Clinic program page
   (each clinic computer's update). A separate file: the dashboard doesn't run scripts written inside a page. */
(function () {
  var track = document.getElementById('dt-track'), bar = document.getElementById('dt-bar'), msg = document.getElementById('dt-msg');
  if (!track) return;
  var asked = parseFloat(track.dataset.asked), skew = Date.now() / 1000 - parseFloat(track.dataset.now);
  var online = track.dataset.online === '1', finished = false;
  function elapsed() { return Date.now() / 1000 - skew - asked; }
  function paint() {
    if (finished) return;
    var s = elapsed(), pct = Math.min(92, s / 60 * 92);   // a minute to the usual answer, never full until it's in
    bar.style.width = pct + '%';
    track.setAttribute('aria-valuenow', Math.round(pct));
    if (online && s > 120) { msg.className = 'cc-msg late'; msg.textContent = "No answer yet. The computer may be asleep or offline; it sends them as soon as it can."; }
  }
  function ask() {
    fetch(location.pathname + '?details=status', {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        if (!d.waiting && d.received_at && d.received_at >= asked - 5) {
          finished = true; track.className = 'cc-track done'; bar.style.width = '100%'; track.setAttribute('aria-valuenow', 100);
          msg.className = 'cc-msg'; msg.textContent = 'Received. You can download them now.';
          // back at this section; the ?received makes it a new page (only a # would just scroll, without the download button)
          setTimeout(function () { location.href = location.pathname + '?received=' + Math.round(d.received_at) + '#agent-details'; }, 900);
          return;
        }
        if (d.online !== online) {
          online = d.online;
          msg.className = 'cc-msg';
          msg.textContent = online ? "Waiting for the clinic's computer. It usually answers within a minute."
                                   : "The computer is off right now. It sends them as soon as it's back on.";
        }
      }).catch(function () {});
  }
  paint(); setInterval(paint, 1000); setInterval(ask, 4000);
})();
(function () {
  var busy = ['waiting', 'downloading', 'checking', 'restarting'];
  function moving() { return [].some.call(document.querySelectorAll('tr[data-row]'), function (tr) { return busy.indexOf(tr.dataset.state) >= 0; }); }
  if (!moving()) return;
  var timer = setInterval(function () {
    fetch(location.pathname + '?status=1', {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        d.rows.forEach(function (x) {
          var tr = document.querySelector('tr[data-row="' + x.id + '"]');
          if (!tr) return;
          tr.dataset.state = x.state;
          tr.querySelector('.cp-v').textContent = x.version;
          var t = tr.querySelector('.cp-track'), p = tr.querySelector('.cp-text');
          if (!t) return;
          t.className = 'cp-track ' + x.state;
          t.firstElementChild.style.width = x.pct + '%';
          t.setAttribute('aria-valuenow', x.pct);
          if (p.textContent !== x.text) p.textContent = x.text;
        });
        if (!moving()) clearInterval(timer);
      }).catch(function () {});
  }, 3000);
})();
/* Dec 27 (Patrice: "it keeps loading even after installing the program"): while the clinic's computer isn't connected,
   the page asks every 5 seconds and shows it as Connected by itself. It stops after 30 minutes (the idle sign-out must
   still come), and never takes the page away while something is being typed. */
(function () {
  if (!document.querySelector('#agent-status[data-wait]')) return;
  var n = 0, timer = setInterval(function () {
    if (++n > 360) { clearInterval(timer); return; }
    if (document.hidden) return;
    fetch(location.pathname + '?details=status', {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var on = document.activeElement;
        if (!d || !d.online || (on && /^(INPUT|SELECT|TEXTAREA)$/.test(on.tagName))) return;
        clearInterval(timer);
        if (window.keepPlace) window.keepPlace();
        location.replace(location.pathname + '?connected=1');
      }).catch(function () {});
  }, 5000);
})();
