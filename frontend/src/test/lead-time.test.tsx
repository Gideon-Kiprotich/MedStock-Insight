import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { DashboardPage } from '../pages/DashboardPage';
import { StockoutRiskPage } from '../pages/StockoutRiskPage';
import { AuthProvider } from '../context/AuthContext';
import { api } from '../api/client';

vi.mock('../api/client', () => ({
  api: {
    getDashboard: vi.fn(),
    getAggregateEvaluation: vi.fn(),
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getRiskAssessments: vi.fn(),
    getRiskExplanation: vi.fn(),
  },
}));

const riskItems = [
  {
    id: 'risk-late',
    facility_id: 'fac-1',
    medicine_id: 'med-late',
    forecast_run_id: 'run-1',
    assessed_at: '2026-10-01T00:00:00Z',
    risk_level: 'HIGH',
    currently_out_of_stock: false,
    days_to_breach: 3,
    projected_breach_date: '2026-10-04',
    projected_stockout_date: '2026-10-05',
    projected_shortage_units: 10,
    inventory_on_hand: 50,
    safety_stock: 100,
    reorder_point: 120,
    lead_time_days: 5,
    order_by_date: '2026-09-29',
    order_too_late: true,
  },
  {
    id: 'risk-order',
    facility_id: 'fac-1',
    medicine_id: 'med-order',
    forecast_run_id: 'run-1',
    assessed_at: '2026-10-01T00:00:00Z',
    risk_level: 'MEDIUM',
    currently_out_of_stock: false,
    days_to_breach: 12,
    projected_breach_date: '2026-10-13',
    projected_stockout_date: '2026-10-14',
    projected_shortage_units: 5,
    inventory_on_hand: 20,
    safety_stock: 30,
    reorder_point: 40,
    lead_time_days: 4,
    order_by_date: '2026-10-09',
    order_too_late: false,
  },
  {
    id: 'risk-none',
    facility_id: 'fac-1',
    medicine_id: 'med-none',
    forecast_run_id: 'run-1',
    assessed_at: '2026-10-01T00:00:00Z',
    risk_level: 'LOW',
    currently_out_of_stock: false,
    days_to_breach: null,
    projected_breach_date: null,
    projected_stockout_date: null,
    projected_shortage_units: 0,
    inventory_on_hand: 200,
    safety_stock: 30,
    reorder_point: 40,
    lead_time_days: null,
    order_by_date: null,
    order_too_late: null,
  },
];

const explanationBase = {
  current_stock: 50,
  safety_stock: 100,
  forecasted_demand: 42,
  forecast_days: 14,
  projected_inventory: -37,
  days_to_breach: 3,
  projected_breach_date: '2026-10-04',
  projected_stockout_date: '2026-10-05',
  risk_level: 'HIGH' as const,
  confirmed_incoming_quantity: 0,
  projected_shortage: 30,
  feasible_donor_facility_id: null,
  feasible_donor_surplus: null,
  recommendation_id: null,
  recommended_quantity: null,
  human_action: 'Manager must approve.',
  note: 'Saved assessment.',
};

function dashboardWith(worklist: unknown[]) {
  return {
    summary: {
      facilities_count: 1,
      medicines_tracked: 3,
      active_stockouts: 0,
      critical_risk_count: 0,
      high_risk_count: 1,
      medium_risk_count: 1,
      low_risk_count: 1,
      order_too_late_count: 1,
      pending_redistribution_count: 0,
      in_transit_transfer_count: 0,
      inventory_health: {
        healthy_count: 1,
        at_risk_count: 1,
        stockout_count: 0,
        not_assessed_count: 0,
      },
      data_timestamp: '2026-10-01T12:00:00Z',
    },
    risk_worklist: worklist,
    redistribution_queue: [],
    recent_transfers: [],
    facility_summaries: [],
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  window.localStorage.clear();
  vi.mocked(api.getFacilities).mockResolvedValue({ data: [], pagination: {} as never });
  vi.mocked(api.getMedicines).mockResolvedValue({ data: [], pagination: {} as never });
  vi.mocked(api.getRiskAssessments).mockResolvedValue({
    data: riskItems,
    pagination: {} as never,
  });
  vi.mocked(api.getAggregateEvaluation).mockResolvedValue(null);
});

afterEach(() => cleanup());

describe('Lead time order timing display', () => {
  it('shows all three display states in the StockoutRiskPage table', async () => {
    render(<StockoutRiskPage />, { wrapper: AuthProvider });

    const lateRow = (await screen.findByText('med-late')).closest('tr');
    const orderRow = screen.getByText('med-order').closest('tr');
    const noneRow = screen.getByText('med-none').closest('tr');
    expect(lateRow).not.toBeNull();
    expect(orderRow).not.toBeNull();
    expect(noneRow).not.toBeNull();

    expect(within(lateRow!).getByText('Too late to order')).toBeInTheDocument();
    expect(within(orderRow!).getByText('Order by 2026-10-09')).toBeInTheDocument();
    expect(within(noneRow!).queryByText(/Too late to order|Order by/)).not.toBeInTheDocument();
  });

  it('shows all three display states in the StockoutRiskPage explanation', async () => {
    vi.mocked(api.getRiskExplanation).mockImplementation(async (id: string) => {
      if (id === 'risk-late') {
        return { ...explanationBase, assessment_id: id, lead_time_days: 5, order_by_date: '2026-09-29', order_too_late: true } as never;
      }
      if (id === 'risk-order') {
        return { ...explanationBase, assessment_id: id, lead_time_days: 4, order_by_date: '2026-10-09', order_too_late: false } as never;
      }
      return { ...explanationBase, assessment_id: id, lead_time_days: null, order_by_date: null, order_too_late: null } as never;
    });
    render(<StockoutRiskPage />, { wrapper: AuthProvider });
    await screen.findByText('med-late');

    const explainButtons = screen.getAllByText('Explain Risk');
    fireEvent.click(explainButtons[0]);
    let dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Too late to order')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByLabelText('Close risk explanation'));

    fireEvent.click(explainButtons[1]);
    dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Order by 2026-10-09')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByLabelText('Close risk explanation'));

    fireEvent.click(explainButtons[2]);
    dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByText(/Too late to order|Order by/)).not.toBeInTheDocument();
  });

  it('shows all three display states and the count on the DashboardPage worklist', async () => {
    const worklist = riskItems.map((item) => ({
      facility_id: item.facility_id,
      facility_code: 'FAC-1',
      facility_name: 'Facility One',
      medicine_id: item.medicine_id,
      medicine_code: item.medicine_id.toUpperCase(),
      generic_name: item.medicine_id,
      current_stock: item.inventory_on_hand,
      safety_stock: item.safety_stock,
      days_until_breach: item.days_to_breach,
      projected_stockout_date: item.projected_stockout_date,
      risk_level: item.risk_level,
      forecast_run_id: item.forecast_run_id,
      assessed_at: item.assessed_at,
      data_classification: 'PREDICTED',
      lead_time_days: item.lead_time_days,
      order_by_date: item.order_by_date,
      order_too_late: item.order_too_late,
    }));
    vi.mocked(api.getDashboard).mockResolvedValue(dashboardWith(worklist) as never);
    render(<DashboardPage onNavigate={vi.fn()} />, { wrapper: AuthProvider });

    await screen.findByText('Priority Stockout Risk Worklist');
    await waitFor(() => expect(screen.getByText(/Too late to order: 1/)).toBeInTheDocument());
    const lateRow = screen.getByText('med-late').closest('tr');
    const orderRow = screen.getByText('med-order').closest('tr');
    const noneRow = screen.getByText('med-none').closest('tr');
    expect(within(lateRow!).getByText('Too late to order')).toBeInTheDocument();
    expect(within(orderRow!).getByText('Order by 2026-10-09')).toBeInTheDocument();
    expect(within(noneRow!).queryByText(/Too late to order|Order by/)).not.toBeInTheDocument();
  });
});
