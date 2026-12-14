#pragma once
static const char PAGE[] = R"HTML(<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Cabinet node</title>
<style>body{font:16px system-ui;max-width:420px;margin:24px auto;padding:0 16px}
b{font-size:1.5em}button{font:inherit;padding:10px 14px;margin:4px 4px 4px 0}</style>
<h1 id=n>Cabinet node</h1><p>Temperature <b id=t>-</b> &deg;C<p>Humidity <b id=h>-</b> %
<p>AI state <b id=a>-</b> <span id=c></span><p>Fan <b id=f>-</b> (<span id=m></span>)
<p><button onclick="s('fan=1')">Fan on</button><button onclick="s('fan=0')">Fan off</button>
<button onclick="s('mode=auto')">Auto</button><p id=e></p>
<script>const $=i=>document.getElementById(i);
async function g(){try{const r=await(await fetch('/api/state')).json();
$('n').textContent=r.node+' v'+r.fw_version;$('t').textContent=r.sensor_ok?r.temperature.toFixed(1):'sensor error';
$('h').textContent=r.sensor_ok?r.humidity.toFixed(1):'-';$('a').textContent=r.ai_label;
$('c').textContent=Math.round(r.ai_conf*100)+'%';$('f').textContent=r.fan?'ON':'OFF';$('m').textContent=r.mode;
$('e').textContent=''}catch(x){$('e').textContent='Connection lost'}}
async function s(b){await fetch('/api/control',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:b});g()}
g();setInterval(g,2000)</script></html>)HTML";
