import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { DashboardPage } from '../pages/DashboardPage';
import { AuthProvider } from '../context/AuthContext';
import { api } from '../api/client';

vi.mock('../api/client', () => ({
  api: {
    getDashboard: vi.fn(),
    getAggregateEvaluation: vi.fn(),
  },
}));

const dashboardData = {
  summary: {
    facilities_count: 2,
    medicines_tracked: 10,
    active_stockouts: 1,
    critical_risk_count: 1,
    high_risk_count: 1,
    medium_risk_count: 0,
    low_risk_count: 1,
    pending_redistribution_count: 0,
    in_transit_transfer_count: 0,
    inventory_health: {
      healthy_count: 2,
      at_risk_count: 1,
      stockout_count: 1,
      not_assessed_count: 235,
    },
    data_timestamp: '2026-09-27T12:00:00Z',
  },
  risk_worklist: [],
  redistribution_queue: [],
  recent_transfers: [],
  facility_summaries: [],
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getDashboard).mockResolvedValue(dashboardData as never);
  vi.mocked(api.getAggregateEvaluation).mockResolvedValue(null);
});

afterEach(() => cleanup());

describe('Dashboard inventory health card', () => {
  it('shows assessed and not assessed pair counts', async () => {
    render(<DashboardPage onNavigate={vi.fn()} />, { wrapper: AuthProvider });

    expect(await screen.findByText('4 pairs assessed, 235 not assessed')).toBeInTheDocument();
  });
});
