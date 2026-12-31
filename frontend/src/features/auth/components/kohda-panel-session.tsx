"use client";

import { useEffect } from "react";

import { publicEnv } from "@/config/public-env";
import { fetchWithCurrentSession } from "@/lib/api/http-client";

import { readAuthSession } from "../lib/auth-storage";

type KohdaPanelWindow = Window & {
  KohdaPanel?: Record<string, unknown>;
};

/**
 * The app signs requests with a bearer token kept in browser storage, so the
 * Kohda panel gets its token through the app's own session (refresh included)
 * rather than a cookie request. Signed out, it gets null.
 */
export function KohdaPanelSession() {
  useEffect(() => {
    const panelWindow = window as KohdaPanelWindow;
    panelWindow.KohdaPanel = Object.assign(panelWindow.KohdaPanel || {}, {
      token: async () => {
        const session = readAuthSession();
        if (!session) return null;
        const response = await fetchWithCurrentSession(
          `${publicEnv.kohdaPanelApiBase}/api/kohda-panel/token`,
          { method: "GET" },
          session.access_token,
        );
        if (!response.ok) return null;
        const { token } = (await response.json()) as { token: string };
        const user = readAuthSession()?.user ?? session.user;
        return { token, name: user.full_name, email: user.email };
      },
    });
  }, []);

  return null;
}
