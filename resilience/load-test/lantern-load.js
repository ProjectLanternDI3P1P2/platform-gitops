// resilience/load-test/lantern-load.js  (T06.6)
//
// Test de charge k6 des API Lantern. Chaque joueur virtuel fait, en boucle :
//   login Keycloak -> classes de héros -> création d'un donjon -> lecture du run et de la carte
//   -> négociation du hub de combat -> classement (privé puis public).
// La charge monte par paliers (STEPS), avec un plateau STEP_HOLD par palier.
//
// Routes issues du dépôt : ingress de chaque overlay et DungeonRunController (dungeon-backend).
//
// Limites connues, à traiter avant de dire que le test couvre "le combat" :
//  - Le combat réel passe par SignalR (/hubs/combats, /hubs/dungeons), non simulé ici.
//    Le script teste seulement la négociation POST /hubs/combats/negotiate.
//  - POST /api/v1/dungeon-runs crée un run avec un gameSessionId aléatoire, sans passer par Player.
//    En production, seul l'appel gRPC de Player désigne les héros du groupe.
//
// Prérequis Keycloak (realm "lantern") :
//  - Le client "lantern-public" est un client public en Standard flow + PKCE. Ce script utilise le
//    "Direct access grants" : à activer sur ce client pendant la fenêtre de test uniquement
//    (le middleware Traefik exige azp = lantern-public), puis à désactiver.
//  - Des comptes de test loadtest001 ... loadtestNNN, même mot de passe (USER_PASSWORD).
//
// Lancer :
//   # 1) Vérification du scénario : 1 joueur, 1 itération
//   k6 run -e SMOKE=1 -e BASE_URL=https://groupe7.diiage.org -e USER_PASSWORD=... lantern-load.js
//   # 2) Test complet, avec export du résumé pour le rapport T06.8
//   k6 run --summary-export=summary.json -e BASE_URL=... -e USER_PASSWORD=... lantern-load.js
//   # Option : métriques k6 vers Prometheus (remote-write receiver requis) pour les voir dans Grafana
//   #   K6_PROMETHEUS_RW_SERVER_URL=http://<prometheus>:9090/api/v1/write k6 run -o experimental-prometheus-rw ...
// Certificat auto-signé : ajouter --insecure-skip-tls-verify (test uniquement).
// Ne pas lancer sans accord de l'équipe : cela charge Keycloak, PostgreSQL et tout le cluster.

import http from 'k6/http';
import { check, group, sleep } from 'k6';

// ---------- Configuration (surchargeable avec -e) ----------
// L'ingress est servi par Traefik (entrypoint "web" aujourd'hui, "websecure" après mise en TLS).
const BASE_URL = __ENV.BASE_URL || 'https://groupe7.diiage.org';
const KC_REALM = __ENV.KC_REALM || 'lantern';
const KC_CLIENT_ID = __ENV.KC_CLIENT_ID || 'lantern-public';
const USER_PREFIX = __ENV.USER_PREFIX || 'loadtest';
const USER_PASSWORD = __ENV.USER_PASSWORD || '';
const USER_COUNT = Number.parseInt(__ENV.USER_COUNT || '100', 10);
const STEP_HOLD = __ENV.STEP_HOLD || '2m'; // durée de chaque palier
const STEP_RAMP = __ENV.STEP_RAMP || '30s'; // montée entre deux paliers
const STEPS = (__ENV.STEPS || '10,25,50,100,150').split(',').map((s) => Number.parseInt(s, 10));
const SMOKE = __ENV.SMOKE === '1';

// ---------- Scénario ----------
const stages = [];
for (const target of STEPS) {
  stages.push({ duration: STEP_RAMP, target }, { duration: STEP_HOLD, target });
}
stages.push({ duration: STEP_RAMP, target: 0 });

export const options = SMOKE
  ? { vus: 1, iterations: 1 }
  : {
      scenarios: {
        players: { executor: 'ramping-vus', startVUs: 0, stages, gracefulRampDown: '30s' },
      },
      // Cibles à remplacer par celles validées avec l'équipe (T06.8).
      thresholds: {
        http_req_failed: ['rate<0.01'],
        http_req_duration: ['p(95)<500', 'p(99)<1500'],
        'http_req_duration{name:login}': ['p(95)<800'],
        'http_req_duration{name:dungeon_run_create}': ['p(95)<800'],
        'http_req_duration{name:leaderboard_heroes}': ['p(95)<500'],
        'http_req_duration{name:leaderboard_public}': ['p(95)<300'],
      },
      summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
    };

// ---------- Utilitaires ----------
function username() {
  const n = ((__VU - 1) % USER_COUNT) + 1;
  return `${USER_PREFIX}${String(n).padStart(3, '0')}`;
}

function uuid4() {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = Math.trunc(Math.random() * 16); // NOSONAR : identifiant de test, pas de besoin cryptographique
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
  });
}

function login() {
  const res = http.post(
    `${BASE_URL}/auth/realms/${KC_REALM}/protocol/openid-connect/token`,
    {
      grant_type: 'password',
      client_id: KC_CLIENT_ID,
      username: username(),
      password: USER_PASSWORD,
    },
    { tags: { name: 'login' } },
  );
  const ok = check(res, {
    'login 200': (r) => r.status === 200,
    'login: access_token présent': (r) => !!r.json('access_token'),
  });
  return ok ? res.json('access_token') : null;
}

function params(token, name) {
  return {
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    tags: { name },
  };
}

function is2xx(r) {
  return r.status >= 200 && r.status < 300;
}

// ---------- Une itération = une session de jeu ----------
export default function playerSession() {
  if (!USER_PASSWORD) {
    throw new Error('USER_PASSWORD manquant : passer -e USER_PASSWORD=...');
  }

  const token = login();
  if (!token) {
    sleep(1);
    return;
  }

  group('player', () => {
    const r = http.get(`${BASE_URL}/api/player/v1/hero-classes`, params(token, 'player_hero_classes'));
    check(r, { 'hero-classes 2xx': is2xx });
  });
  sleep(1);

  let runId = null;
  let seed = null;
  group('dungeon', () => {
    const create = http.post(
      `${BASE_URL}/api/v1/dungeon-runs`,
      JSON.stringify({ gameSessionId: uuid4() }),
      params(token, 'dungeon_run_create'),
    );
    check(create, { 'dungeon-run create 201': (r) => r.status === 201 || r.status === 200 });
    try {
      runId = create.json('id');
      seed = create.json('seed');
    } catch (e) {
      // Réponse non JSON (erreur HTTP) : déjà signalée par le check "dungeon-run create" ci-dessus.
      // On ignore l'exception volontairement et on saute les appels qui ont besoin de l'id.
      runId = null;
    }
    if (runId) {
      const get = http.get(`${BASE_URL}/api/v1/dungeon-runs/${runId}`, params(token, 'dungeon_run_get'));
      check(get, { 'dungeon-run get 2xx': is2xx });
    }
    if (seed) {
      const map = http.get(
        `${BASE_URL}/api/v1/dungeons/${encodeURIComponent(seed)}/map`,
        params(token, 'dungeon_map'),
      );
      check(map, { 'dungeon map 2xx': is2xx });
    }
  });
  sleep(1);

  group('combat', () => {
    // Le service combat n'expose aucune route REST publique : son ingress ne route que
    // /hubs/combats (et /api/v1/monster-types, absent du code de combat-backend : 404).
    // On teste donc la négociation SignalR : elle traverse Traefik, le contrôle du JWT et le pod
    // combat-api. Le combat lui-même (WebSocket) n'est pas simulé.
    const r = http.post(
      `${BASE_URL}/hubs/combats/negotiate?negotiateVersion=1`,
      null,
      params(token, 'combat_hub_negotiate'),
    );
    check(r, { 'combat hub negotiate 200': (res) => res.status === 200 });
  });
  sleep(1);

  group('leaderboard', () => {
    const heroes = http.get(`${BASE_URL}/api/leaderboard/v1/heroes`, params(token, 'leaderboard_heroes'));
    check(heroes, { 'leaderboard heroes 2xx': is2xx });
    const pub = http.get(`${BASE_URL}/api/leaderboard/v1/public`, { tags: { name: 'leaderboard_public' } });
    check(pub, { 'leaderboard public 200': (r) => r.status === 200 });
  });

  sleep(1 + Math.random() * 2); // NOSONAR : temps de réflexion aléatoire du joueur, pas de besoin cryptographique
}
