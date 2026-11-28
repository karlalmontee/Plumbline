import { BaseEntity, normalizeName } from "@shared";
import formatLabel from "@shared/format";
import * as fmt from "@shared/format";
import { isValidToken } from "./helpers";

/** Authentication service extending BaseEntity. */
export class AuthService extends BaseEntity {
  static createDefault(): AuthService {
    return new AuthService("default");
  }

  formatAudit(user: string): string {
    return `${super.describe()}:${fmt.normalizeName(user)}`;
  }

  async login(username: string, token: string): Promise<string> {
    if (!isValidToken(token)) {
      return "";
    }
    const clean = normalizeName(username);
    const audit = this.formatAudit(clean);
    console.log(audit);
    return formatLabel(clean);
  }
}

export function bootDefaultService(): AuthService {
  return AuthService.createDefault();
}
