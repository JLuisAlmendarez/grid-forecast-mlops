// Sube la carga de /predict hasta que el HPA agrega réplicas. Si no cumple los límites, k6 termina con error.
import http from "k6/http";
import { check } from "k6";

const REGIONS = ["CISO", "ERCO", "MISO", "NYIS", "PJM"];
const PEAK = Number(__ENV.PEAK || 150); // requests por segundo
const HOLD = __ENV.HOLD || "4m";

export const options = {
  // El Service reparte conexiones, no requests: reutilizarlas dejaría sin trabajo a las réplicas nuevas.
  noVUConnectionReuse: true,
  scenarios: {
    predict: {
      // Llegan al ritmo indicado aunque la API se atrase, como usuarios reales.
      executor: "ramping-arrival-rate",
      startRate: 5,
      timeUnit: "1s",
      preAllocatedVUs: 50,
      maxVUs: 300,
      stages: [
        { target: PEAK, duration: __ENV.RAMP || "2m" },
        { target: PEAK, duration: HOLD },
        { target: 0, duration: "15s" },
      ],
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<50"], // ms, el mismo límite que la alerta LatenciaAlta
    http_req_failed: ["rate<0.01"],
    checks: ["rate>0.99"],
    dropped_iterations: ["count<100"], // k6 no alcanzó a mandar la carga pedida
  },
  summaryTrendStats: ["med", "p(95)", "p(99)", "max"],
};

// Entra directo al Service, sin pasar por el Gateway, así que escribe la IP que este pondría. Con miles
// de clientes distintos no topa con el límite por IP, que queda igual para todos los demás.
const randomIp = () => `10.99.${Math.floor(Math.random() * 64)}.${Math.floor(Math.random() * 256)}`;

export default function () {
  const region = REGIONS[Math.floor(Math.random() * REGIONS.length)];
  const response = http.get(`${__ENV.API_URL}/predict/${region}`, {
    headers: { "X-Forwarded-For": randomIp() },
    tags: { name: "/predict/{region}" },
  });
  check(response, { "responde con una predicción": (r) => r.status === 200 && r.json("demand_mwh") > 0 });
}
