<!doctype html>
<!-- Listing rendered by JavaScript 1.2 s after load. Window-sticker links share the VIN. -->
<html><head><meta charset="utf-8"><title>New Cars, Trucks, SUVs For Sale | Alpha Motors</title>
<style>body{font-family:Arial,sans-serif} .card{border:1px solid #ccc;margin:10px;padding:10px;width:320px;display:inline-block}
.img{width:300px;height:150px;background:#ddd}</style></head>
<body>
<form id="aspnetForm" method="post" action="/searchnew.aspx">
  <h1>New Vehicles for Sale</h1>
  <input type="search" placeholder="Search by Make, Model, or Keyword"><button type="button">Search</button>
  <div id="results">Loading vehicles...</div>
</form>
<script>
const cars = [
  {t: "2025 Ford Mustang EcoBoost Premium", u: "/new-Plainfield-2025-Ford-Mustang-EcoBoost+Premium-1FA6P8TH7S5114367", vin: "1FA6P8TH7S5114367"},
  {t: "2026 Nissan Z Performance", u: "/new-Avon-2026-Nissan-Z-Performance-JN1BZ4BH3TM501621", vin: "JN1BZ4BH3TM501621"},
];
setTimeout(() => {
  document.getElementById('results').innerHTML = cars.map(c => `
    <div class="card">
      <a href="/windowsticker.aspx?vin=${c.vin}">Window Sticker</a>
      <a href="${c.u}"><div class="img"></div></a>
      <a href="${c.u}"><h3>${c.t}</h3></a>
      <div>VIN: ${c.vin}</div>
      <button type="button">Confirm Availability</button>
    </div>`).join('');
}, 1200);
</script>
</body></html>
