import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { StockoutRiskPage } from '../pages/StockoutRiskPage';
import { AuthProvider } from '../context/AuthContext';
import { api } from '../api/client';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getRiskAssessments: vi.fn(),
    getRiskExplanation: vi.fn(),
  },
}));

const riskItems = [
  {
    id: 'risk-transfer',
    facility_id: 'fac-1',
    medicine_id: 'med-transfer',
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
    transfer_in_quantity: 40,
    transfer_out_quantity: 15,
  },
  {
    id: 'risk-no-transfer',
    facility_id: 'fac-1',
    medicine_id: 'med-no-transfer',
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
    transfer_in_quantity: 0,
    transfer_out_quantity: null,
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

beforeEach(() => {
  vi.resetAllMocks();
  window.localStorage.clear();
  vi.mocked(api.getFacilities).mockResolvedValue({ data: [], pagination: {} as never });
  vi.mocked(api.getMedicines).mockResolvedValue({ data: [], pagination: {} as never });
  vi.mocked(api.getRiskAssessments).mockResolvedValue({
    data: riskItems,
    pagination: {} as never,
  });
});

afterEach(() => cleanup());

describe('Open transfer display', () => {
  it('shows transfer quantities on the StockoutRiskPage table only when above zero', async () => {
    render(<StockoutRiskPage />, { wrapper: AuthProvider });

    const transferRow = (await screen.findByText('med-transfer')).closest('tr');
    const noTransferRow = screen.getByText('med-no-transfer').closest('tr');
    expect(transferRow).not.toBeNull();
    expect(noTransferRow).not.toBeNull();

    expect(within(transferRow!).getByText('Incoming by transfer: 40')).toBeInTheDocument();
    expect(within(transferRow!).getByText('Reserved for transfer: 15')).toBeInTheDocument();
    expect(
      within(noTransferRow!).queryByText(/Incoming by transfer|Reserved for transfer/)
    ).not.toBeInTheDocument();
  });

  it('shows transfer quantities in the StockoutRiskPage explanation only when above zero', async () => {
    vi.mocked(api.getRiskExplanation).mockImplementation(async (id: string) => {
      if (id === 'risk-transfer') {
        return {
          ...explanationBase,
          assessment_id: id,
          transfer_in_quantity: 40,
          transfer_out_quantity: 15,
        } as never;
      }
      return {
        ...explanationBase,
        assessment_id: id,
        transfer_in_quantity: 0,
        transfer_out_quantity: null,
      } as never;
    });
    render(<StockoutRiskPage />, { wrapper: AuthProvider });
    await screen.findByText('med-transfer');

    const explainButtons = screen.getAllByText('Explain Risk');
    fireEvent.click(explainButtons[0]);
    let dialog = await screen.findByRole('dialog');
    await waitFor(() =>
      expect(within(dialog).getByText('Incoming by transfer: 40')).toBeInTheDocument()
    );
    expect(within(dialog).getByText('Reserved for transfer: 15')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByLabelText('Close risk explanation'));

    fireEvent.click(explainButtons[1]);
    dialog = await screen.findByRole('dialog');
    await waitFor(() =>
      expect(within(dialog).getByText(/Forecasted demand:/)).toBeInTheDocument()
    );
    expect(
      within(dialog).queryByText(/Incoming by transfer|Reserved for transfer/)
    ).not.toBeInTheDocument();
  });
});
