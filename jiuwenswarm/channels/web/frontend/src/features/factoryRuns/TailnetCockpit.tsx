import { useEffect, useState } from 'react';
import { CapsulesWorkspace } from './CapsulesWorkspace';
import { SoftwareFactoryPage } from './SoftwareFactoryPage';
import { CockpitErrorBoundary } from './cockpit/CockpitErrorBoundary';
import { navigationSection, readFactoryLocation, type FactoryEntry } from './softwareFactoryNav';

const defaultEntry: FactoryEntry = { view: 'optimize' };

function currentEntry(): FactoryEntry {
  const { hash, pathname, search } = window.location;
  return readFactoryLocation(hash, pathname, search) ?? defaultEntry;
}

export function TailnetCockpit() {
  const [entry, setEntry] = useState(currentEntry);

  useEffect(() => {
    const syncLocation = () => setEntry(currentEntry());
    window.addEventListener('hashchange', syncLocation);
    window.addEventListener('popstate', syncLocation);
    return () => {
      window.removeEventListener('hashchange', syncLocation);
      window.removeEventListener('popstate', syncLocation);
    };
  }, []);

  return (
    <main className="flex h-screen min-h-0 flex-col" data-testid="factory-runs-tailnet-shell">
      <CockpitErrorBoundary
        scope={navigationSection(entry) === 'capabilityCapsules' ? 'Capability Capsules' : 'Software Factory Cockpit'}
        resetKeys={[entry.view, 'loop' in entry ? entry.loop : '', 'stage' in entry ? entry.stage : '']}
      >
        {navigationSection(entry) === 'capabilityCapsules' ? (
          <CapsulesWorkspace entry={entry} />
        ) : (
          <SoftwareFactoryPage entry={entry} />
        )}
      </CockpitErrorBoundary>
    </main>
  );
}
