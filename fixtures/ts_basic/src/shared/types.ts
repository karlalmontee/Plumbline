export class BaseEntity {
  id: string;

  constructor(id: string) {
    this.id = id;
  }

  describe(): string {
    return this.id;
  }
}
