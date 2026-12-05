import { API_TRANSPORT, CLOUD_ENV_ID } from "./config";
import { getSession } from "./services/session";

App({
  onLaunch() {
    if (API_TRANSPORT.mode === "cloud" && wx.cloud && typeof wx.cloud.init === "function") {
      wx.cloud.init({ env: CLOUD_ENV_ID });
    }
    // The page owns retry and status presentation.
    getSession().catch(() => {});
  },
});
