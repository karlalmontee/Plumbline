import { BaseEntity, normalizeName } from "@shared";
import formatLabel from "@shared/format";
import { isValidToken } from "./helpers";

/** Authentication service extending BaseEntity. */
export class AuthService extends BaseEntity {
  async login(username: string, token: string): Promise<string> {
    if (!isValidToken(token)) {
      return "";
    }
    const clean = normalizeName(username);
    return formatLabel(clean);
  }
}
