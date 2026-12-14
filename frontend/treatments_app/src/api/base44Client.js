import { farmData } from "@/lib/farmData";
import { restoreBakAISession, signOut } from "@/lib/bakaiLogin";

// Local BakAI-II compatibility shim (zero external Base44 SDK dependency).
const entityProxy = (name) => ({
  list: (sort, limit, skip) => farmData.list(name, sort, limit, skip),
  filter: (query, sort, limit, skip) => farmData.filter(name, query, sort, limit, skip),
  get: (id) => farmData.get(name, id),
  create: (data) => farmData.create(name, data),
  update: (id, data) => farmData.update(name, id, data),
  delete: (id) => farmData.delete(name, id),
});

export const base44 = {
  entities: {
    DrugCatalog: entityProxy("DrugCatalog"),
    MethodCatalog: entityProxy("MethodCatalog"),
    SyncMeta: entityProxy("SyncMeta"),
    AllowedCow: entityProxy("AllowedCow"),
    NoaDiagnosis: entityProxy("NoaDiagnosis"),
    InjectionTask: entityProxy("InjectionTask"),
    InjectionRules: entityProxy("InjectionRules"),
  },
  functions: {
    invoke: async (_fnName, payload) => farmData.filter(payload?.entity || "InjectionTask", payload?.query || {}),
  },
  auth: {
    me: () => restoreBakAISession(),
    logout: () => signOut(),
    redirectToLogin: () => {},
    setToken: () => {},
  },
  users: {
    inviteUser: async () => ({ ok: false }),
  },
};
