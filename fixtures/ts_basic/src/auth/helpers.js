/** Check whether a token string is non-empty. */
export function isValidToken(token) {
  return typeof token === "string" && token.length > 0;
}

export const hashToken = (token) => {
  return token ? `h:${token.length}` : "";
};
