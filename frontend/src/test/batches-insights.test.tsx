import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { InventoryPage } from '../pages/InventoryPage';
import { StockoutRiskPage } from '../pages/StockoutRiskPage';
import { DashboardPage } from '../pages/DashboardPage';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';
import type { User } from '../types/api';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getInventoryBalances: vi.fn(),
    getInventoryTransactions: vi.fn(),
    createTransaction: vi.fn(),
    getRiskAssessments: vi.fn(),
    getRiskExplanation: vi.fn(),
    getDashboard: vi.fn(),
    getAggregateEvaluation: vi.fn(),
    getSettings: vi.fn(),
    getLatestRefreshJob: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({ useAuth: vi.fn() }));

const admin: User = {
  id: 'usr-admin',
  email: 'admin@test.example',
  full_name: 'Test Administrator',
  role: { id: 'r-1', code: 'ADMINISTRATOR', name: 'Administrator' },
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const facility = { id: 'fac-1', code: 'F1', name: 'Test Facility', is_active: true, created_at: '' };
const medicine = {
  id: 'med-1',
  code: 'M1',
  generic_name: 'Amoxicillin',
  strength: '500 mg',
  dosage_form: 'Capsule',
  unit_of_measure: 'capsules',
  is_active: true,
  created_at: '',
};

const riskAssessment = {
  id: 'risk-1',
  facility_id: 'fac-1',
  medicine_id: 'med-1',
  forecast_run_id: 'run-1',
  assessed_at: '2027-01-01T00:00:00Z',
  risk_level: 'HIGH' as const,
  currently_out_of_stock: false,
  days_to_breach: 4,
  projected_breach_date: '2027-01-05',
  projected_stockout_date: '2027-01-06',
  projected_shortage_units: 20,
  inventory_on_hand: 100,
  expired_quantity: 15,
  safety_stock: 40,
  reorder_point: 50,
};

const explanationBase = {
  assessment_id: 'risk-1',
  current_stock: 100,
  safety_stock: 40,
  forecasted_demand: 20,
  forecast_days: 14,
  projected_inventory: 80,
  days_to_breach: 4,
  projected_breach_date: '2027-01-05',
  projected_stockout_date: '2027-01-06',
  risk_level: 'HIGH' as const,
  confirmed_incoming_quantity: 0,
  projected_shortage: 20,
  feasible_donor_facility_id: null,
  feasible_donor_surplus: null,
  recommendation_id: null,
  recommended_quantity: null,
  human_action: 'Manager must approve.',
  note: 'Saved assessment.',
};

function dashboardWithSummary(summaryOverrides: Record<string, unknown> = {}) {
  return {
    summary: {
      facilities_count: 1,
      medicines_tracked: 1,
      active_stockouts: 0,
      critical_risk_count: 0,
      high_risk_count: 0,
      medium_risk_count: 0,
      low_risk_count: 0,
      pending_redistribution_count: 0,
      in_transit_transfer_count: 0,
      expired_batches_count: 3,
      expiring_soon_batches_count: 5,
      inventory_health: {
        healthy_count: 1,
        at_risk_count: 0,
        stockout_count: 0,
        not_assessed_count: 0,
      },
      data_timestamp: '2027-01-01T12:00:00Z',
      ...summaryOverrides,
    },
    risk_worklist: [],
    redistribution_queue: [],
    recent_transfers: [],
    facility_summaries: [],
  };
}

beforeEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.mocked(useAuth).mockReturnValue({ user: admin } as never);
  vi.mocked(api.getFacilities).mockResolvedValue({
    data: [facility],
    pagination: { page: 1, page_size: 50, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getMedicines).mockResolvedValue({
    data: [medicine],
    pagination: { page: 1, page_size: 200, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getInventoryTransactions).mockResolvedValue({
    data: [],
    pagination: { page: 1, page_size: 25, total: 0, total_pages: 0 },
  } as never);
  vi.mocked(api.getRiskAssessments).mockResolvedValue({
    data: [riskAssessment],
    pagination: { page: 1, page_size: 50, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getRiskExplanation).mockResolvedValue({
    ...explanationBase,
    expired_quantity: 15,
  } as never);
  vi.mocked(api.getDashboard).mockResolvedValue(dashboardWithSummary() as never);
  vi.mocked(api.getAggregateEvaluation).mockResolvedValue(null);
  vi.mocked(api.getSettings).mockResolvedValue(null);
  vi.mocked(api.getLatestRefreshJob).mockResolvedValue(null);
});

afterEach(() => cleanup());

describe('Inventory expired and usable display', () => {
  it('shows expired and usable quantities when they differ from on hand', async () => {
    vi.mocked(api.getInventoryBalances).mockResolvedValue({
      data: [
        {
          id: 'bal-1',
          facility_id: 'fac-1',
          medicine_id: 'med-1',
          quantity_on_hand: 100,
          expired_quantity: 20,
          usable_quantity: 80,
        },
        {
          id: 'bal-2',
          facility_id: 'fac-1',
          medicine_id: 'med-1',
          quantity_on_hand: 50,
          expired_quantity: 0,
          usable_quantity: 50,
        },
      ],
      pagination: { page: 1, page_size: 200, total: 2, total_pages: 1 },
    } as never);
    render(<InventoryPage />);

    const row = (await screen.findByText('100')).closest('tr');
    expect(within(row!).getByText('100')).toBeInTheDocument();
    expect(within(row!).getByText('20')).toBeInTheDocument();
    expect(within(row!).getByText('80')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Expired' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Usable' })).toBeInTheDocument();
  });

  it('omits expired and usable columns when every balance has no expired stock', async () => {
    vi.mocked(api.getInventoryBalances).mockResolvedValue({
      data: [
        {
          id: 'bal-1',
          facility_id: 'fac-1',
          medicine_id: 'med-1',
          quantity_on_hand: 50,
          expired_quantity: 0,
          usable_quantity: 50,
        },
      ],
      pagination: { page: 1, page_size: 200, total: 1, total_pages: 1 },
    } as never);
    render(<InventoryPage />);
    await screen.findByText('50');
    expect(screen.queryByRole('columnheader', { name: 'Expired' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Usable' })).not.toBeInTheDocument();
  });
});

describe('Stockout risk expired stock display', () => {
  it('shows expired stock excluded only when above zero in the table and explanation', async () => {
    vi.mocked(api.getRiskAssessments).mockResolvedValue({
      data: [
        riskAssessment,
        {
          ...riskAssessment,
          id: 'risk-2',
          risk_level: 'LOW',
          expired_quantity: 0,
        },
      ],
      pagination: { page: 1, page_size: 50, total: 2, total_pages: 1 },
    } as never);
    vi.mocked(api.getRiskExplanation).mockImplementation(async (id: string) => ({
      ...explanationBase,
      assessment_id: id,
      expired_quantity: id === 'risk-1' ? 15 : 0,
    }) as never);
    render(<StockoutRiskPage />);

    await screen.findByText('Expired stock excluded: 15');
    const firstRow = screen.getByText('Expired stock excluded: 15').closest('tr');
    expect(within(firstRow!).getByText('Expired stock excluded: 15')).toBeInTheDocument();
    const rows = screen.getAllByRole('row');
    const secondRow = rows[2];
    expect(within(secondRow).queryByText(/Expired stock excluded/)).not.toBeInTheDocument();

    fireEvent.click(within(firstRow!).getByRole('button', { name: 'Explain Risk' }));
    let dialog = await screen.findByRole('dialog', { name: 'Risk explanation' });
    await waitFor(() =>
      expect(within(dialog).getByText('Expired stock excluded: 15')).toBeInTheDocument(),
    );
    fireEvent.click(within(dialog).getByLabelText('Close risk explanation'));

    fireEvent.click(within(secondRow).getByRole('button', { name: 'Explain Risk' }));
    dialog = await screen.findByRole('dialog', { name: 'Risk explanation' });
    await waitFor(() => expect(within(dialog).getByText(/Current stock:/)).toBeInTheDocument());
    expect(within(dialog).queryByText(/Expired stock excluded/)).not.toBeInTheDocument();
  });
});

describe('Dashboard batch expiry counts', () => {
  it('shows expired and expiring-soon counts that navigate to the Batches page', async () => {
    const onNavigate = vi.fn();
    render(<DashboardPage onNavigate={onNavigate} />);

    const expiredButton = await screen.findByRole('button', { name: /Expired batches/i });
    expect(expiredButton).toHaveTextContent('3');
    fireEvent.click(expiredButton);
    expect(onNavigate).toHaveBeenCalledWith('batches');

    const soonButton = screen.getByRole('button', { name: /Expiring soon/i });
    expect(soonButton).toHaveTextContent('5');
    fireEvent.click(soonButton);
    expect(onNavigate).toHaveBeenCalledTimes(2);
    expect(onNavigate).toHaveBeenLastCalledWith('batches');
  });
});
