"""Web-Dashboard + eingebauter Scheduler.

Zeigt Gewinn/Verlust, offene Positionen und Trade-Historie an. Bietet zwei
Aktionen: "Stop & Auszahlen" (alle Positionen sofort in Cash umwandeln und
Handel stoppen) und "Weiter" (Stopp wieder aufheben).

Läuft als ein einzelner Prozess: Flask-Server im Vordergrund, ein
Hintergrund-Thread ruft periodisch runner.run_once() auf.
"""

from __future__ import annotations

import threading
import time
import traceback

from flask import Flask, render_template_string, redirect, url_for, jsonify

import config
import runner
from portfolio import Portfolio
from data import fetch_last_price
from metrics import total_fees_paid, max_drawdown, win_rate, closed_trade_returns_pct

app = Flask(__name__)

# Schuetzt gegen gleichzeitigen Zugriff auf die Portfolio-Datei: der
# Hintergrund-Scheduler und jeder Seitenaufruf (der jetzt auch run_once()
# ausloest) laufen als getrennte Threads im selben Prozess.
_state_lock = threading.Lock()

STYLE_BLOCK = """<style>
    :root {
      --bg: #f5f6f8;
      --card-bg: #ffffff;
      --border: #e3e5e8;
      --text: #1a1d21;
      --text-muted: #6b7280;
      --positive: #16803c;
      --positive-bg: #e7f6ec;
      --negative: #c92a2a;
      --negative-bg: #fdecec;
      --accent: #2563eb;
      --row-hover: #f9fafb;
      --shadow: 0 1px 3px rgba(0,0,0,0.06);
    }
    [data-theme="dark"] {
      --bg: #14161a;
      --card-bg: #1d2025;
      --border: #2c3037;
      --text: #e8eaed;
      --text-muted: #9aa0a8;
      --positive: #4ade80;
      --positive-bg: #14301f;
      --negative: #f87171;
      --negative-bg: #351717;
      --accent: #60a5fa;
      --row-hover: #23262c;
      --shadow: 0 1px 3px rgba(0,0,0,0.4);
    }
    * { box-sizing: border-box; }
    html { overflow-x: hidden; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
      max-width: 720px; margin: 0 auto; padding: 1.5rem 1rem 3rem;
      background: var(--bg); color: var(--text);
      transition: background 0.15s ease, color 0.15s ease;
      overflow-x: hidden; word-wrap: break-word;
    }
    .topbar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 1.25rem; }
    h1 { font-size: 1.4rem; margin: 0; }
    h3 { margin: 0 0 0.75rem 0; font-size: 1rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.03em; }
    .theme-toggle {
      border: 1px solid var(--border); background: var(--card-bg); color: var(--text);
      border-radius: 999px; width: 2.4rem; height: 2.4rem; font-size: 1.1rem;
      cursor: pointer; display: flex; align-items: center; justify-content: center;
      box-shadow: var(--shadow);
    }
    .card {
      background: var(--card-bg); border: 1px solid var(--border); border-radius: 12px;
      padding: 1.25rem; margin: 0 0 1rem 0; box-shadow: var(--shadow);
    }
    .equity-row { display: flex; align-items: baseline; gap: 0.6rem; flex-wrap: wrap; }
    .equity { font-size: 2.4rem; font-weight: 700; letter-spacing: -0.02em; }
    .pct { font-size: 1.1rem; font-weight: 600; padding: 0.15rem 0.55rem; border-radius: 999px; }
    .pct.positive { color: var(--positive); background: var(--positive-bg); }
    .pct.negative { color: var(--negative); background: var(--negative-bg); }
    .subline { color: var(--text-muted); font-size: 0.85rem; margin: 0.4rem 0 0.75rem; }
    .status { display: inline-block; padding: 0.25rem 0.65rem; border-radius: 999px; font-size: 0.78rem; font-weight: 600; letter-spacing: 0.02em; }
    .status.halted { background: var(--negative-bg); color: var(--negative); }
    .status.running { background: var(--positive-bg); color: var(--positive); }
    .sparkline { display: block; margin-top: 0.75rem; width: 100%; height: 48px; }
    .actions { display: flex; gap: 0.6rem; margin-bottom: 1rem; }
    button {
      font-size: 0.9rem; font-weight: 600; padding: 0.6rem 1.1rem; border-radius: 8px;
      border: none; cursor: pointer; flex: 1;
    }
    button:disabled { opacity: 0.4; cursor: default; }
    .stop { background: var(--negative); color: white; }
    .resume { background: var(--positive); color: white; }
    .table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; }
    table { width: 100%; min-width: 460px; border-collapse: collapse; font-size: 0.85rem; }
    th { text-align: left; padding: 6px 8px; color: var(--text-muted); font-weight: 600; border-bottom: 1px solid var(--border); white-space: nowrap; }
    td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--border); font-variant-numeric: tabular-nums; white-space: nowrap; }
    tr:hover td { background: var(--row-hover); }
    .side-BUY { color: var(--positive); font-weight: 600; }
    .side-SELL { color: var(--negative); font-weight: 600; }
    .sig-BUY { color: var(--positive); font-weight: 700; }
    .sig-SELL { color: var(--negative); font-weight: 700; }
    .sig-HOLD { color: var(--text-muted); }
    .has-pos { opacity: 0.55; }
    .fee-line { color: var(--text-muted); font-size: 0.8rem; margin: 0.3rem 0 0; }
    .empty { color: var(--text-muted); font-size: 0.9rem; margin: 0; }
    .footer { color: var(--text-muted); font-size: 0.78rem; margin-top: 1.5rem; text-align: center; }

    .navlink { color: var(--accent); text-decoration: none; font-size: 0.85rem; font-weight: 600; }
    .navlink:hover { text-decoration: underline; }
    .stat-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 0.75rem; }
    .stat-box { background: var(--row-hover); border-radius: 8px; padding: 0.75rem; }
    .stat-box .label { color: var(--text-muted); font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.03em; }
    .stat-box .value { font-size: 1.3rem; font-weight: 700; margin-top: 0.15rem; }
    .big-sparkline { width: 100%; height: 140px; display: block; }

    @media (max-width: 420px) {
      body { padding: 1rem 0.75rem 2.5rem; }
      .equity { font-size: 1.9rem; }
      h1 { font-size: 1.2rem; }
      .actions { flex-direction: column; }
      table { font-size: 0.78rem; min-width: 400px; }
      .stat-grid { grid-template-columns: 1fr 1fr; }
    }

    /* Breiterer Desktop/Laptop-Bildschirm: mehr Platz nutzen, weniger scrollen */
    @media (min-width: 900px) {
      body { max-width: 1180px; }
      .two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; align-items: start; }
      .stat-grid { grid-template-columns: repeat(4, 1fr); }
    }
  </style>"""

THEME_SCRIPT = """<script>
    (function () {
      var root = document.documentElement;
      var stored = localStorage.getItem('theme');
      var prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
      var theme = stored || (prefersDark ? 'dark' : 'light');
      root.setAttribute('data-theme', theme);

      var btn = document.getElementById('themeToggle');
      if (btn) {
        btn.addEventListener('click', function () {
          var current = root.getAttribute('data-theme');
          var next = current === 'dark' ? 'light' : 'dark';
          root.setAttribute('data-theme', next);
          try { localStorage.setItem('theme', next); } catch (e) {}
        });
      }
    })();
  </script>"""

TEMPLATE = """
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>Paper Trader Dashboard</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="refresh" content="30">
  """ + STYLE_BLOCK + """
</head>
<body>
  <div class="topbar">
    <h1>📈 Paper Trader</h1>
    <div style="display:flex; align-items:center; gap:1rem;">
      <a class="navlink" href="{{ url_for('stats_page') }}">Statistik →</a>
      <button class="theme-toggle" id="themeToggle" type="button" title="Dark/Light umschalten">🌓</button>
    </div>
  </div>

  <div class="two-col">
  <div>
  <div class="card">
    <div class="equity-row">
      <span class="equity">{{ equity|round(2) }} USD</span>
      <span class="pct {{ 'positive' if pct_change >= 0 else 'negative' }}">{{ '%+.1f'|format(pct_change) }}%</span>
      <span class="status {{ 'halted' if halted else 'running' }}">{{ 'GESTOPPT' if halted else 'AKTIV' }}</span>
    </div>
    <p class="subline">
      Start: {{ start_usd }} USD ({{ start_chf }} CHF) &middot;
      entspricht aktuell ca. {{ equity_chf|round(2) }} CHF
    </p>
    <p class="fee-line">
      Netto nach simulierten Gebühren ({{ fee_pct }}%/Trade-Seite): <strong>{{ net_equity|round(2) }} USD</strong>
      ({{ '%+.1f'|format(net_pct_change) }}%) &middot; bisher {{ total_fees|round(3) }} USD Gebühren simuliert
    </p>
    {{ sparkline|safe }}
  </div>

  <div class="actions">
    <form method="post" action="{{ url_for('stop') }}" style="flex:1">
      <button class="stop" type="submit" {{ 'disabled' if halted else '' }}>⏹ Stop &amp; Auszahlen</button>
    </form>
    <form method="post" action="{{ url_for('resume') }}" style="flex:1">
      <button class="resume" type="submit" {{ 'disabled' if not halted else '' }}>▶ Weiter</button>
    </form>
  </div>

  <div class="card">
    <h3>Offene Positionen</h3>
    {% if positions %}
    <div class="table-wrap">
    <table>
      <tr><th>Asset</th><th>Menge</th><th>Einstieg</th><th>SL</th><th>TP</th></tr>
      {% for p in positions %}
      <tr><td>{{ p.asset }}</td><td>{{ '%.6f'|format(p.quantity) }}</td>
          <td>{{ '%.2f'|format(p.entry_price) }}</td>
          <td>{{ '%.2f'|format(p.stop_loss) }}</td>
          <td>{{ '%.2f'|format(p.take_profit) }}</td></tr>
      {% endfor %}
    </table>
    </div>
    {% else %}
    <p class="empty">Keine offenen Positionen.</p>
    {% endif %}
  </div>
  </div>

  <div>
  <div class="card">
    <h3>Marktübersicht ({{ overview|length }} Assets)</h3>
    {% if overview %}
    <div class="table-wrap">
    <table>
      <tr><th>Asset</th><th>Preis</th><th>MA-Abstand</th><th>RSI</th><th>Signal</th></tr>
      {% for o in overview %}
      <tr class="{{ 'has-pos' if o.has_position else '' }}">
        <td>{{ o.asset }}{{ ' 🔵' if o.has_position else '' }}</td>
        {% if o.error %}
        <td colspan="4">Fehler beim Laden</td>
        {% else %}
        <td>{{ o.price_display }}</td>
        <td>{{ '%+.2f'|format(o.ma_diff_pct) }}%</td>
        <td>{{ '%.0f'|format(o.rsi) if o.rsi is not none else '-' }}</td>
        <td class="sig-{{ o.signal }}">{{ o.signal }}</td>
        {% endif %}
      </tr>
      {% endfor %}
    </table>
    </div>
    {% else %}
    <p class="empty">Noch keine Daten geladen.</p>
    {% endif %}
  </div>

  <div class="card">
    <h3>Letzte Trades</h3>
    {% if trades %}
    <div class="table-wrap">
    <table>
      <tr><th>Zeit</th><th>Seite</th><th>Asset</th><th>Menge</th><th>Preis</th><th>Grund</th></tr>
      {% for t in trades %}
      <tr><td>{{ t.timestamp[:16] }}</td><td class="side-{{ t.side }}">{{ t.side }}</td><td>{{ t.asset }}</td>
          <td>{{ '%.6f'|format(t.quantity) }}</td><td>{{ '%.2f'|format(t.price) }}</td>
          <td>{{ t.reason }}</td></tr>
      {% endfor %}
    </table>
    </div>
    {% else %}
    <p class="empty">Noch keine Trades.</p>
    {% endif %}
  </div>
  </div>
  </div>

  <p class="footer">
    Simuliertes Geld (Paper Trading). Automatischer Handels-Check alle
    {{ interval_hours }} Std. Diese Seite aktualisiert sich selbst alle 30 Sek.
  </p>

  """ + THEME_SCRIPT + """
</body>
</html>
"""

STATS_TEMPLATE = """
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>Statistik - Paper Trader</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  """ + STYLE_BLOCK + """
</head>
<body>
  <div class="topbar">
    <h1>📊 Statistik</h1>
    <div style="display:flex; align-items:center; gap:1rem;">
      <a class="navlink" href="{{ url_for('index') }}">← Dashboard</a>
      <button class="theme-toggle" id="themeToggle" type="button" title="Dark/Light umschalten">🌓</button>
    </div>
  </div>

  <div class="card">
    <h3>Equity-Verlauf (gesamt)</h3>
    {{ big_sparkline|safe }}
    <p class="subline">{{ equity_points }} Datenpunkte seit Start</p>
  </div>

  <div class="card">
    <h3>Kennzahlen</h3>
    <div class="stat-grid">
      <div class="stat-box"><div class="label">Trades gesamt</div><div class="value">{{ total_trades }}</div></div>
      <div class="stat-box"><div class="label">Abgeschlossen</div><div class="value">{{ closed_trades }}</div></div>
      <div class="stat-box"><div class="label">Trefferquote</div><div class="value">{{ '%.0f'|format(win_rate_pct) }}%</div></div>
      <div class="stat-box"><div class="label">Max. Drawdown</div><div class="value">{{ '%.1f'|format(max_dd_pct) }}%</div></div>
      <div class="stat-box"><div class="label">Bester Trade</div><div class="value">{{ '%+.1f'|format(best_trade_pct) if best_trade_pct is not none else '-' }}%</div></div>
      <div class="stat-box"><div class="label">Schlechtester Trade</div><div class="value">{{ '%+.1f'|format(worst_trade_pct) if worst_trade_pct is not none else '-' }}%</div></div>
      <div class="stat-box"><div class="label">Ø Gewinn-Trade</div><div class="value">{{ '%+.1f'|format(avg_win_pct) if avg_win_pct is not none else '-' }}%</div></div>
      <div class="stat-box"><div class="label">Ø Verlust-Trade</div><div class="value">{{ '%+.1f'|format(avg_loss_pct) if avg_loss_pct is not none else '-' }}%</div></div>
    </div>
  </div>

  <div class="card">
    <h3>Brutto vs. Netto (nach simulierten Gebühren)</h3>
    <div class="stat-grid">
      <div class="stat-box"><div class="label">Brutto-Equity</div><div class="value">{{ '%.2f'|format(equity) }} USD</div></div>
      <div class="stat-box"><div class="label">Netto-Equity</div><div class="value">{{ '%.2f'|format(net_equity) }} USD</div></div>
      <div class="stat-box"><div class="label">Gebühren simuliert</div><div class="value">{{ '%.3f'|format(total_fees) }} USD</div></div>
      <div class="stat-box"><div class="label">Gebühren-Anteil</div><div class="value">{{ '%.1f'|format(fee_drag_pct) }}% v. Gewinn</div></div>
    </div>
  </div>

  <div class="card">
    <h3>Asset-Universum</h3>
    <p class="subline">{{ universe_count }} Assets aktiv, backtest-geprüft (~208 Tage Historie je Asset).</p>
  </div>

  <p class="footer">
    Konfiguration: MA{{ fast_ma }}/{{ slow_ma }} Crossover + RSI-Filter, {{ risk_pct }}% Risiko/Trade,
    SL {{ sl_pct }}% / TP {{ tp_pct }}%, kein Martingale.
  </p>

  """ + THEME_SCRIPT + """
</body>
</html>
"""


def _sparkline_svg(equity_curve: list, points: int = 40, width: int = 640, height: int = 48) -> str:
    """Erzeugt eine kleine SVG-Sparkline der letzten Equity-Werte, server-seitig."""
    values = [p["equity"] for p in equity_curve[-points:]]
    if len(values) < 2:
        return ""

    lo, hi = min(values), max(values)
    span = hi - lo if hi != lo else 1.0
    pad = 4
    usable_h = height - 2 * pad
    step = width / (len(values) - 1)

    coords = []
    for i, v in enumerate(values):
        x = i * step
        y = pad + usable_h * (1 - (v - lo) / span)
        coords.append(f"{x:.1f},{y:.1f}")

    trend_up = values[-1] >= values[0]
    color = "var(--positive)" if trend_up else "var(--negative)"
    points_attr = " ".join(coords)

    return (
        f'<svg class="sparkline" viewBox="0 0 {width} {height}" preserveAspectRatio="none">'
        f'<polyline points="{points_attr}" fill="none" stroke="{color}" '
        f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round" '
        f'vector-effect="non-scaling-stroke"/>'
        f"</svg>"
    )


def _current_prices() -> dict:
    prices = {}
    for asset, symbol in config.BINANCE_SYMBOLS.items():
        try:
            prices[asset] = fetch_last_price(symbol)
        except Exception:
            pass
    return prices


@app.route("/")
def index():
    # Jeder Seitenaufruf löst selbst einen frischen Handels-Check aus,
    # nicht nur der Hintergrund-Scheduler alle 15 Min.
    with _state_lock:
        try:
            overview = runner.run_once() or []
        except Exception:
            traceback.print_exc()
            overview = []
        portfolio = Portfolio(config.STATE_FILE, config.START_CAPITAL_USD)

    prices = _current_prices()
    equity = portfolio.equity(prices) if prices else portfolio.state.cash
    pct_change = (equity / config.START_CAPITAL_USD - 1) * 100

    fees = total_fees_paid(portfolio.state.trades, config.TAKER_FEE_PCT)
    net_equity = equity - fees
    net_pct_change = (net_equity / config.START_CAPITAL_USD - 1) * 100

    return render_template_string(
        TEMPLATE,
        equity=equity,
        equity_chf=equity / config.CHF_TO_USD_RATE,
        pct_change=pct_change,
        net_equity=net_equity,
        net_pct_change=net_pct_change,
        total_fees=fees,
        fee_pct=round(config.TAKER_FEE_PCT * 100, 2),
        start_usd=round(config.START_CAPITAL_USD, 2),
        start_chf=config.START_CAPITAL_CHF,
        halted=portfolio.state.halted,
        positions=list(portfolio.state.positions.values()),
        trades=list(reversed(portfolio.state.trades[-15:])),
        overview=overview,
        interval_hours=config.RUN_INTERVAL_HOURS,
        sparkline=_sparkline_svg(portfolio.state.equity_curve),
    )


@app.route("/stats")
def stats_page():
    portfolio = Portfolio(config.STATE_FILE, config.START_CAPITAL_USD)
    prices = _current_prices()
    equity = portfolio.equity(prices) if prices else portfolio.state.cash
    fees = total_fees_paid(portfolio.state.trades, config.TAKER_FEE_PCT)
    net_equity = equity - fees

    returns = closed_trade_returns_pct(portfolio.state.trades)
    wins = [r for r in returns if r > 0]
    losses = [r for r in returns if r <= 0]
    gross_profit = equity - config.START_CAPITAL_USD

    return render_template_string(
        STATS_TEMPLATE,
        equity=equity,
        net_equity=net_equity,
        total_fees=fees,
        fee_drag_pct=(fees / gross_profit * 100) if gross_profit > 0 else 0.0,
        total_trades=len(portfolio.state.trades),
        closed_trades=len(returns),
        win_rate_pct=win_rate(portfolio.state.trades) * 100,
        max_dd_pct=max_drawdown(portfolio.state.equity_curve) * 100,
        best_trade_pct=max(returns) if returns else None,
        worst_trade_pct=min(returns) if returns else None,
        avg_win_pct=(sum(wins) / len(wins)) if wins else None,
        avg_loss_pct=(sum(losses) / len(losses)) if losses else None,
        universe_count=len(config.UNIVERSE),
        fast_ma=config.FAST_MA,
        slow_ma=config.SLOW_MA,
        risk_pct=round(config.MAX_RISK_PER_TRADE * 100),
        sl_pct=round(config.STOP_LOSS_PCT * 100),
        tp_pct=round(config.TAKE_PROFIT_PCT * 100),
        equity_points=len(portfolio.state.equity_curve),
        big_sparkline=_sparkline_svg(portfolio.state.equity_curve, points=200, width=1100, height=140),
    )


@app.route("/api/status")
def api_status():
    """JSON-Schnittstelle für Automationen (z.B. Apple Kurzbefehle).

    Kein Login/Auth - nur übers private Tailscale-Netz gedacht, nicht
    öffentlich exponieren.
    """
    portfolio = Portfolio(config.STATE_FILE, config.START_CAPITAL_USD)
    prices = _current_prices()
    equity = portfolio.equity(prices) if prices else portfolio.state.cash
    pct_change = (equity / config.START_CAPITAL_USD - 1) * 100
    fees = total_fees_paid(portfolio.state.trades, config.TAKER_FEE_PCT)
    net_equity = equity - fees

    last_trade = portfolio.state.trades[-1] if portfolio.state.trades else None

    return jsonify({
        "equity_usd": round(equity, 2),
        "equity_chf": round(equity / config.CHF_TO_USD_RATE, 2),
        "pct_change": round(pct_change, 2),
        "net_equity_usd": round(net_equity, 2),
        "net_pct_change": round((net_equity / config.START_CAPITAL_USD - 1) * 100, 2),
        "halted": portfolio.state.halted,
        "open_positions": len(portfolio.state.positions),
        "open_position_assets": list(portfolio.state.positions.keys()),
        "total_trades": len(portfolio.state.trades),
        "win_rate_pct": round(win_rate(portfolio.state.trades) * 100, 1),
        "max_drawdown_pct": round(max_drawdown(portfolio.state.equity_curve) * 100, 1),
        "last_trade": {
            "asset": last_trade.asset,
            "side": last_trade.side,
            "price": last_trade.price,
            "reason": last_trade.reason,
            "timestamp": last_trade.timestamp,
        } if last_trade else None,
    })


@app.route("/stop", methods=["POST"])
def stop():
    prices = _current_prices()
    with _state_lock:
        portfolio = Portfolio(config.STATE_FILE, config.START_CAPITAL_USD)
        portfolio.manual_stop_and_cashout(prices)
        portfolio.record_equity_point(prices)
        portfolio.save()
    return redirect(url_for("index"))


@app.route("/resume", methods=["POST"])
def resume():
    with _state_lock:
        portfolio = Portfolio(config.STATE_FILE, config.START_CAPITAL_USD)
        portfolio.resume()
        portfolio.save()
    return redirect(url_for("index"))


def _scheduler_loop():
    while True:
        with _state_lock:
            try:
                runner.run_once()
            except Exception:
                traceback.print_exc()
        time.sleep(config.RUN_INTERVAL_HOURS * 3600)


if __name__ == "__main__":
    thread = threading.Thread(target=_scheduler_loop, daemon=True)
    thread.start()
    app.run(host="0.0.0.0", port=config.DASHBOARD_PORT)
