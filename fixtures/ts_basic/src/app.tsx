import React from "react";
import { AuthService } from "@/auth/service";
import { cleanName } from "@shared";

export function LoginView({ user }: { user: string }) {
  const svc = new AuthService("default");
  return <div>{cleanName(user)} {svc.describe()}</div>;
}
