import { getSession } from "./services/session";

App({
  onLaunch() {
    // The page owns retry and status presentation.
    getSession().catch(() => {});
  },
});
