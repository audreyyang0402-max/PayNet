"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";

// UI visibility only. API endpoints validate the actual session token.
export function useSignedIn() {
  const [signedIn, setSignedIn] = useState(false);
  const pathname = usePathname();
  useEffect(() => {
    const sync = () => setSignedIn(Boolean(localStorage.getItem("token")));
    sync();
    window.addEventListener("storage", sync);
    window.addEventListener("focus", sync);
    window.addEventListener("auth-change", sync);
    return () => {
      window.removeEventListener("storage", sync);
      window.removeEventListener("focus", sync);
      window.removeEventListener("auth-change", sync);
    };
  }, [pathname]);
  return signedIn;
}
