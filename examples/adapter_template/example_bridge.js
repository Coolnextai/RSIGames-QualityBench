/* Track B White-Box RSIGames-Play Bridge for SUBLEVEL 07
 * Rules strictly enforced:
 * - READ-ONLY state sensor via window.__dbg (zero HP/score/ammo/cooldown tampering)
 * - LEGAL HUMAN INPUTS ONLY: WASD, Shift, Space, KeyR, mousemove(movementX/Y), mousedown/up
 */
(() => {
  if (window.__rsiBridge) return;
  const PI = Math.PI;
  let lastHp = 100;
  let lastKills = 0;
  let lastWave = 0;
  let mouseDownL = false;
  let mouseDownR = false;

  function normAngle(a) {
    while (a > PI) a -= PI * 2;
    while (a < -PI) a += PI * 2;
    return a;
  }

  function setMouseBtn(btn, want) {
    if (btn === 0 && want !== mouseDownL) {
      mouseDownL = want;
      document.dispatchEvent(new MouseEvent(want ? 'mousedown' : 'mouseup', { button: 0, bubbles: true }));
    }
    if (btn === 2 && want !== mouseDownR) {
      mouseDownR = want;
      document.dispatchEvent(new MouseEvent(want ? 'mousedown' : 'mouseup', { button: 2, bubbles: true }));
    }
  }

  function nudgeAim(dx, dy) {
    // Bounded human-speed mouse delta per 60ms tick
    const mx = Math.max(-42, Math.min(42, Math.round(dx)));
    const my = Math.max(-28, Math.min(28, Math.round(dy)));
    if (mx !== 0 || my !== 0) {
      document.dispatchEvent(new MouseEvent('mousemove', { movementX: mx, movementY: my, bubbles: true }));
    }
  }

  function analyzeScene() {
    const dbg = window.__dbg;
    if (!dbg || !dbg.st) return null;
    const st = dbg.st();
    const cam = dbg.camera;
    const yaw = cam ? cam.rotation.y : 0;
    const pitch = cam ? cam.rotation.x : 0;
    const px = st.pos[0], py = st.pos[1] + 1.68, pz = st.pos[2];
    const dronesRaw = dbg.drones ? dbg.drones() : [];
    const drones = dronesRaw.map((d, i) => {
      const dx = d.p[0] - px;
      const dy = d.p[1] - py;
      const dz = d.p[2] - pz;
      const horiz = Math.hypot(dx, dz) || 0.001;
      const dist = Math.hypot(dx, dy, dz);
      // Camera looks along -Z when yaw=0: forward = (-sin(yaw), 0, -cos(yaw))
      const wantYaw = Math.atan2(-dx, -dz);
      const wantPitch = Math.atan2(dy, horiz);
      const dyaw = normAngle(wantYaw - yaw);
      const dpitch = wantPitch - pitch;
      return {
        idx: i,
        pos: d.p,
        hp: Math.round(d.hp),
        state: d.s,
        dist: +dist.toFixed(2),
        dyaw: +dyaw.toFixed(3),
        dpitch: +dpitch.toFixed(3),
        ang_err: +Math.hypot(dyaw, dpitch).toFixed(3),
      };
    });
    drones.sort((a, b) => {
      // Prioritize charging drones, then closest angular/spatial distance
      const pa = (a.state === 'charge' ? 0 : 10) + a.dist * 0.4 + a.ang_err * 3;
      const pb = (b.state === 'charge' ? 0 : 10) + b.dist * 0.4 + b.ang_err * 3;
      return pa - pb;
    });
    const charging = drones.some(d => d.state === 'charge');
    return { st, yaw: +yaw.toFixed(3), pitch: +pitch.toFixed(3), drones, charging };
  }

  window.__rsiBridge = {
    startSequence() {
      // Click ENTER button first so initAudio() runs cleanly under real user gesture,
      // then ensure pointer-lock state is enabled for headless mousemove/mousedown events.
      const go = document.getElementById('go');
      if (go) {
        const r = go.getBoundingClientRect();
        setTimeout(() => {
          if (window.__dbg && window.__dbg.st && window.__dbg.st().state !== 'playing') {
            window.__dbg.start();
          } else if (window.__dbg && window.__dbg.start) {
            // Ensure locked=true in headless mode where requestPointerLock may not grant
            const s = window.__dbg.st();
            if (s.state === 'playing' && !document.pointerLockElement) {
              window.__dbg.start();
            }
          }
        }, 450);
        return [{ type: 'click', x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2), ms: 700 }];
      }
      return [];
    },

    observe() {
      const a = analyzeScene();
      if (!a) return { observation: { ready: false }, actions: [], result: null };
      const { st, drones, charging } = a;

      // Detect high-value impact events for 100ms burst capture
      let impact = null;
      if (st.kills > lastKills) {
        impact = 'kill';
      } else if (st.hp < lastHp - 5) {
        impact = 'damage';
      } else if (st.wave > lastWave && st.wave > 1) {
        impact = 'wave_clear';
      }
      lastHp = st.hp;
      lastKills = st.kills;
      lastWave = st.wave;

      let result = null;
      if (st.state === 'win') result = 'victory';
      else if (st.state === 'over' || st.state === 'dead') result = 'defeat';

      const actions = [
        { id: 'engage_hipfire', description: 'Track nearest drone and fire hipfire bursts while strafing' },
        { id: 'engage_ads_precision', description: 'Aim down sights (RMB) at nearest drone optic weakspot with controlled bursts' },
        { id: 'evade_strafe', description: 'Sprint-strafe perpendicular to dodge incoming charging plasma bolt' },
        { id: 'tactical_reload', description: 'Reload carbine (R) while strafing toward cover' },
        { id: 'reposition_center', description: 'Move toward arena center while scanning for newly spawned drones' },
      ];

      const decision_trigger = charging || st.ammo <= 5 || st.hp <= 45 || drones.length === 0;
      return {
        observation: {
          state: st.state,
          hp: Math.round(st.hp),
          ammo: st.ammo,
          res: st.res,
          wave: st.wave,
          kills: st.kills,
          drones_count: drones.length,
          bolts: st.bolts,
          charging_threat: charging,
          pos: st.pos,
          time: st.time,
          nearest_drone: drones[0] || null,
          hazards: drones.slice(0, 5),
        },
        actions,
        counts: { kills: st.kills, wave: st.wave, ammo: st.ammo, hp: Math.round(st.hp) },
        decision_trigger,
        impact_event: impact,
        result,
        hints: charging ? ['enemy_charging_plasma'] : (st.ammo <= 6 ? ['low_ammo'] : []),
      };
    },

    computeInputs(cmd) {
      const a = analyzeScene();
      if (!a) return { hold_keys: [] };
      if (a.st.state === 'menu' || a.st.state === 'paused') {
        const go = document.getElementById('go');
        if (go && !document.getElementById('menu').classList.contains('hide')) {
          go.click();
          if (window.__dbg && window.__dbg.start) window.__dbg.start();
        }
        return { hold_keys: [] };
      }
      if (a.st.state !== 'playing') {
        setMouseBtn(0, false);
        setMouseBtn(2, false);
        return { hold_keys: [] };
      }
      const { st, drones } = a;
      const act = cmd.action;
      const target = drones[0];
      const t = performance.now() / 1000;
      const strafeKey = Math.sin(t * 1.4) >= 0 ? 'KeyD' : 'KeyA';
      const hold_keys = [];
      const tap_keys = [];

      if (act === 'tactical_reload') {
        setMouseBtn(0, false);
        setMouseBtn(2, false);
        if (st.ammo < 30 && st.res > 0) tap_keys.push('KeyR');
        hold_keys.push(strafeKey, 'KeyS');
        return { hold_keys, tap_keys };
      }

      if (act === 'evade_strafe') {
        setMouseBtn(2, false);
        hold_keys.push('ShiftLeft', 'KeyW', strafeKey);
        if (target) {
          // Keep aiming roughly toward threat while dodging
          nudgeAim(-target.dyaw / 0.0021 * 0.45, -target.dpitch / 0.0021 * 0.45);
          setMouseBtn(0, target.ang_err < 0.16 && st.ammo > 0);
        } else {
          setMouseBtn(0, false);
        }
        return { hold_keys, tap_keys };
      }

      if (act === 'reposition_center' || !target) {
        setMouseBtn(0, false);
        setMouseBtn(2, false);
        // Move gently toward center (0, 0) and scan horizontally
        hold_keys.push('KeyW');
        nudgeAim(16, 0);
        return { hold_keys, tap_keys };
      }

      const useAds = (act === 'engage_ads_precision');
      setMouseBtn(2, useAds);
      const sens = useAds ? (0.0021 * 0.55) : 0.0021;
      // Camera yaw decreases with +movementX, pitch decreases with +movementY
      nudgeAim(-target.dyaw / sens * 0.65, -target.dpitch / sens * 0.65);

      const aligned = target.ang_err < (useAds ? 0.09 : 0.14);
      setMouseBtn(0, aligned && st.ammo > 0);
      if (st.ammo === 0 && st.res > 0) tap_keys.push('KeyR');

      // Keep comfortable engagement distance (5-10m) and gentle strafe
      if (target.dist < 4.5) hold_keys.push('KeyS');
      else if (target.dist > 11.0) hold_keys.push('KeyW');
      if (!useAds || target.state === 'charge') hold_keys.push(strafeKey);

      return { hold_keys, tap_keys };
    },
  };
})();
