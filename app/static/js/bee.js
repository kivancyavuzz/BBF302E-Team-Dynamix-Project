/* The bee that sits on the edge of a card and watches.

   Its seat is the element marked data-bee-seat, else the first card of the
   page. It takes a place on the top edge where it covers no text and no
   button; if there is none, it tries the next card, and at last the corner of
   the window. data-bee-at="0.2" asks for a place near 20 % of the width. While
   a city is typed the bee flies to that field.

   It can be picked up and thrown: it swings from the pointer, falls a little
   when let go, catches itself with its wings and flies back to its seat. A tap
   makes it hop. It is decoration: hidden from screen readers, and without
   these movements when the system asks for reduced motion. */
(function () {
  var guest = document.getElementById("bee-guest"), main = document.querySelector("main");
  if (!guest || !main) { return; }
  var svg = guest.querySelector(".bee"), feet = guest.querySelector(".feet"), look = guest.querySelector(".look");
  var calm = matchMedia("(prefers-reduced-motion: reduce)");
  var W = 54, H = 64, FEET = 5, HOVER = 18;

  /* ---------------------------------------------------------------- the seat */
  var field = null, seat = null;

  function box(el) {
    var r = el.getBoundingClientRect();
    if (/^(H\d|P|LI|LABEL|DIV|SPAN)$/.test(el.tagName)) {            /* the text, not the full line */
      var range = document.createRange(); range.selectNodeContents(el); r = range.getBoundingClientRect();
    }
    return r;
  }
  function obstacles() {
    return Array.prototype.map.call(main.querySelectorAll("h1,h2,h3,p,a,button,label,input,select,.alert,.breadcrumb,.text-muted,.badge,.nav,.plan-day"), box)
      .filter(function (r) { return r.width && r.height; });
  }
  function free(x, y, blocks) {
    return !blocks.some(function (r) { return r.left < x + W + 6 && r.right > x - 6 && r.top < y + H - FEET - 2 && r.bottom > y + 6; });
  }
  function on(el, x, y) {
    return { el: el, x: Math.round(x + scrollX), y: Math.round(y + scrollY), photo: !!el.closest(".cover") || el.hasAttribute("data-bee-photo") };
  }
  function findSeat() {
    if (field) {
      var f = field.getBoundingClientRect();
      return on(field, f.right - W - 6, f.top - H + FEET);
    }
    var seats = Array.prototype.slice.call(main.querySelectorAll("[data-bee-seat]"))
      .concat(Array.prototype.slice.call(main.querySelectorAll(".card:not(.trip-card):not(.trip-sections)"), 0, 6),
              Array.prototype.slice.call(main.querySelectorAll(".trip-sections,.trip-card"), 0, 2));
    var blocks = obstacles();
    for (var i = 0; i < seats.length; i++) {
      var r = seats[i].getBoundingClientRect(), y = r.top - H + FEET;
      if (r.width < W + 40) { continue; }
      var at = seats[i].dataset.beeAt, last = r.right - W - 26, want = at ? r.left + r.width * at : last, places = [];
      for (var x = last; x > r.left + 14; x -= 12) { places.push(x); }
      places.sort(function (a, b) { return Math.abs(a - want) - Math.abs(b - want); });
      for (var k = 0; k < places.length; k++) {
        if (free(places[k], y, blocks)) { return on(seats[i], places[k], y); }
      }
    }
    return { corner: true };
  }
  /* Where the seat is on the page now; the corner moves when the page scrolls. */
  function home() {
    if (!seat.corner) { return seat; }
    return { x: scrollX + document.documentElement.clientWidth - W - 14, y: scrollY + innerHeight - H + FEET };
  }

  /* ---------------------------------------------------------------- the body
     All distances are page pixels, all speeds pixels per second. */
  var mode = "rest";                            /* rest, held, fly, land */
  var x = 0, y = 0, vx = 0, vy = 0;             /* place and speed */
  var tilt = 0, spin = 0;                       /* degrees, and degrees per second */
  var turn = 1;                                 /* 1 looks left as drawn, -1 looks right */
  var lift = 1, squash = 1, bounce = 0;         /* size in the hand, height on landing */
  var facing = 1, air = 0, descending = false, frame = 0, then = 0;
  var hand = { x: 0, y: 0, px: 0, py: 0, gx: 0, gy: 0, moved: 0, since: 0, id: null };

  function clamp(value, low, high) { return Math.max(low, Math.min(high, value)); }
  function toward(value, goal, rate, dt) { return value + (goal - value) * (1 - Math.exp(-rate * dt)); }

  function draw() {
    guest.style.transform = "translate3d(" + x.toFixed(2) + "px," + (y + (1 - squash) * (H / 2 - FEET)).toFixed(2) + "px,0)";
    svg.style.transform = "rotate(" + tilt.toFixed(2) + "deg) scale(" + (turn * lift * (2 - squash)).toFixed(3) + "," + (lift * squash).toFixed(3) + ")";
    feet.style.transform = "rotate(" + (tilt * turn * .55).toFixed(1) + "deg)";
    var speed = Math.max(300, Math.hypot(vx, vy));
    look.style.transform = "translate(" + (vx / speed * turn * 15).toFixed(1) + "px," + (vy / speed * 12).toFixed(1) + "px)";
  }
  function rest() {
    mode = "rest";
    cancelAnimationFrame(frame); frame = 0;
    var h = home();
    x = h.x; y = h.y; vx = vy = tilt = spin = bounce = 0; turn = lift = squash = 1;
    svg.style.transform = feet.style.transform = look.style.transform = "";
    guest.style.transform = "translate(" + x + "px," + y + "px)";
    guest.classList.remove("held", "flying", "loose");
    guest.classList.toggle("on-photo", !!seat.photo);
    guest.classList.toggle("corner", !!seat.corner);
    guest.classList.add("seated");
  }
  function swing(goal, stiff, damp, dt) {
    spin += (stiff * (goal - tilt) - damp * spin) * dt;
    tilt += spin * dt;
  }

  function hold(dt) {
    /* The grabbed point stays under the pointer; the body swings below it. */
    var px = hand.x + scrollX, py = hand.y + scrollY;
    vx = toward(vx, (px - hand.px) / dt, 26, dt); vy = toward(vy, (py - hand.py) / dt, 26, dt);
    hand.px = px; hand.py = py;
    for (var left = dt; left > 0; left -= 1 / 240) { swing(clamp(vx * .045, -42, 42), 150, 9, Math.min(left, 1 / 240)); }
    lift = toward(lift, 1.14, 18, dt); turn = toward(turn, turn < 0 ? -1 : 1, 18, dt); squash = toward(squash, 1, 18, dt);
    var a = tilt * Math.PI / 180, gx = hand.gx * turn * lift, gy = hand.gy * lift;
    x = px - W / 2 - (gx * Math.cos(a) - gy * Math.sin(a));
    y = py - H / 2 - (gx * Math.sin(a) + gy * Math.cos(a));
    inside();
  }
  /* Never past the edges of the page, so the page does not start to scroll. */
  function inside() {
    var page = document.documentElement, right = page.clientWidth - W - 22, low = Math.max(page.scrollHeight, innerHeight) - H - 24;
    if (x < 8 || x > right) { x = clamp(x, 8, right); vx *= -.4; }
    if (y < 4 || y > low) { y = clamp(y, 4, low); vy *= -.4; }
  }

  function fly(dt) {
    var h = home(), dx = h.x - x, dy = h.y - HOVER - y, far = Math.hypot(dx, dy);
    air += dt;
    /* The wings need a moment to catch the fall. */
    var grip = clamp((air - .1) / .42, 0, 1); grip = grip * grip * (3 - 2 * grip);
    if (descending) {
      x = toward(x, h.x, 14, dt); vx = toward(vx, 0, 14, dt); vy += 620 * dt; y += vy * dt;
      swing(0, 160, 20, dt); turn = toward(turn, 1, 20, dt);
      if (y >= h.y) { y = h.y; x = h.x; bounce = -clamp(vy / 34, 2.5, 5); vx = vy = 0; mode = "land"; air = 0; guest.classList.remove("flying"); }
      return;
    }
    var drag = 1.2 + 9 * grip;
    vx += (38 * grip * dx - drag * vx) * dt;
    vy += (38 * grip * dy - drag * vy + 1500 * (1 - grip) + 900 * grip * Math.min(1, far / 140) * Math.cos(air * 13)) * dt;
    var speed = Math.hypot(vx, vy);
    if (speed > 1500) { vx *= 1500 / speed; vy *= 1500 / speed; }
    x += vx * dt; y += vy * dt;
    if (air < .5) { inside(); }
    swing(clamp(vx * .024, -26, 26), 170, 17, dt);
    if (far > 70 && Math.abs(vx) > 90) { facing = vx > 0 ? -1 : 1; } else if (far < 45) { facing = 1; }
    turn = toward(turn, facing, 15, dt);
    lift = toward(lift, 1, 9, dt); squash = toward(squash, 1, 18, dt);
    if (air > .4 && far < 12 && speed < 150) { descending = true; vy = Math.max(vy, 0); }
    if (air > 5) { rest(); }
  }
  function land(dt) {
    air += dt;
    var h = home(); x = h.x; y = h.y;
    bounce += (430 * (1 - squash) - 15 * bounce) * dt; squash += bounce * dt;
    swing(0, 160, 20, dt); turn = toward(turn, 1, 20, dt); lift = toward(lift, 1, 20, dt);
    if (air > .75) { rest(); }
  }
  function tick(now) {
    var dt = clamp((now - then) / 1000, .001, .034); then = now;
    if (mode === "held") { hold(dt); }
    for (var left = dt; left > 1e-6 && (mode === "fly" || mode === "land"); left -= 1 / 240) {
      (mode === "fly" ? fly : land)(Math.min(left, 1 / 240));
    }
    if (mode === "rest") { return; }
    draw();
    frame = requestAnimationFrame(tick);
  }
  function start(next) {
    mode = next; air = 0; descending = false;
    guest.classList.remove("corner");
    guest.classList.add("loose");
    guest.classList.toggle("held", next === "held");
    guest.classList.toggle("flying", next === "fly");
    if (!frame) { then = performance.now(); frame = requestAnimationFrame(tick); }
  }
  function goHome(upward) {
    seat = findSeat();
    if (calm.matches) { rest(); return; }
    if (upward) { vy = -upward; }
    start("fly");
  }

  /* ---------------------------------------------------------------- the hand */
  guest.addEventListener("pointerdown", function (event) {
    if (event.button || hand.id !== null) { return; }
    var h = mode === "rest" ? home() : { x: x, y: y }, a = -tilt * Math.PI / 180;
    x = h.x; y = h.y;
    hand.id = event.pointerId; hand.x = event.clientX; hand.y = event.clientY; hand.moved = 0; hand.since = event.timeStamp;
    hand.px = hand.x + scrollX; hand.py = hand.y + scrollY;
    var gx = hand.px - x - W / 2, gy = hand.py - y - H / 2;
    hand.gx = (gx * Math.cos(a) - gy * Math.sin(a)) / (turn * lift || 1);
    hand.gy = (gx * Math.sin(a) + gy * Math.cos(a)) / lift;
    vx = vy = 0;
    guest.setPointerCapture(event.pointerId);
    document.documentElement.classList.add("bee-in-hand");
    start("held");
  });
  guest.addEventListener("pointermove", function (event) {
    if (event.pointerId !== hand.id) { return; }
    hand.moved += Math.hypot(event.clientX - hand.x, event.clientY - hand.y);
    hand.x = event.clientX; hand.y = event.clientY;
  });
  guest.addEventListener("touchstart", function (event) { event.preventDefault(); }, { passive: false });      /* the finger moves the bee, not the page */
  function release(event) {
    if (event.pointerId !== hand.id) { return; }
    hand.id = null;
    document.documentElement.classList.remove("bee-in-hand");
    var tap = hand.moved < 5 && event.timeStamp - hand.since < 300;
    vx = clamp(vx, -1300, 1300); vy = clamp(vy, -1300, 1300);
    goHome(tap ? 420 : 0);
  }
  guest.addEventListener("pointerup", release);
  guest.addEventListener("pointercancel", release);
  guest.addEventListener("lostpointercapture", release);
  guest.addEventListener("mousedown", function (event) { event.preventDefault(); });      /* no text selection, and a field keeps its focus */

  /* ---------------------------------------------------------------- the page */
  function settle() {
    var before = seat; seat = findSeat();
    if (mode !== "rest") { return; }                                /* it is on its way and sees the new seat */
    if (before && !calm.matches && before.el !== seat.el && performance.now() > 1500) { start("fly"); return; }
    rest();
  }
  settle();
  if (window.ResizeObserver) { new ResizeObserver(settle).observe(main); }
  addEventListener("resize", settle);
  addEventListener("load", settle);

  main.addEventListener("focusin", function (event) {
    if (event.target.matches('input[name="city"]')) { field = event.target; if (mode !== "held") { goHome(180); } }
  });
  main.addEventListener("focusout", function (event) {
    if (event.target === field) { field = null; if (mode !== "held") { goHome(180); } }
  });

  /* Both bees look at the pointer. */
  var eyes = Array.prototype.slice.call(document.querySelectorAll(".bee .look")), waiting = false;
  addEventListener("pointermove", function (event) {
    if (waiting) { return; }
    waiting = true;
    requestAnimationFrame(function () {
      waiting = false;
      eyes.forEach(function (eye) {
        if (eye === look && mode !== "rest") { return; }
        var r = eye.closest("svg").getBoundingClientRect();
        var dx = event.clientX - (r.left + r.width * .32), dy = event.clientY - (r.top + r.height * .42);
        var far = Math.max(60, Math.hypot(dx, dy));
        eye.style.transform = "translate(" + (dx / far * 15).toFixed(1) + "px," + (dy / far * 12).toFixed(1) + "px)";
      });
    });
  }, { passive: true });
})();
