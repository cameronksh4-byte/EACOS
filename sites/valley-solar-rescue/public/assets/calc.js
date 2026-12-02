// Rough Rio Grande Valley yield: about 1,350-1,550 kWh per kW per year on a good roof.
// A planning range only, not a guarantee.
(function () {
  var kw = document.getElementById('kw');
  var out = document.getElementById('out');
  if (!kw || !out) return;
  var es = document.documentElement.lang === 'es';
  function calc() {
    var v = parseFloat(kw.value);
    if (!(v > 0)) { out.textContent = es ? 'Escriba un número' : 'Enter a number'; return; }
    var lo = Math.round(v * 1350 / 12 / 10) * 10;
    var hi = Math.round(v * 1550 / 12 / 10) * 10;
    out.textContent = (es ? 'Promedio mensual: ' : 'Monthly average: ') + lo.toLocaleString() + '–' + hi.toLocaleString() + ' kWh';
  }
  kw.addEventListener('input', calc);
  calc();
})();
