import type { Facility, RoleCode, User } from '../types/api';

export function isOfficer(user: User | null | undefined): boolean {
  return user?.role.code === 'INVENTORY_OFFICER';
}

export function scopeFacilities(
  user: User | null | undefined,
  facilities: Facility[],
): Facility[] {
  if (!isOfficer(user)) return facilities;
  return facilities.filter((facility) => facility.id === user?.facility_id);
}

export function canViewPage(role: RoleCode | undefined, page: string): boolean {
  if (page === 'reports') return role !== 'INVENTORY_OFFICER';
  if (page === 'users') return role === 'ADMINISTRATOR';
  return true;
}
