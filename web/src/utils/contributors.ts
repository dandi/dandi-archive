import type { Organization, Person } from '@/types';

/**
 * Display a contributor's name as `First Last`. Organization names are
 * returned unchanged.
 */
export function formatContributorName(contributor: Person | Organization): string {
  const name = contributor.name ?? '';
  if (contributor.schemaKey !== 'Person') {
    return name;
  }
  const [family, ...given] = name.split(',').map((part) => part.trim());
  return `${given.join(' ')} ${family}`.trim();
}
