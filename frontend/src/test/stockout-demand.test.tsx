import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { ForecastsPage } from '../pages/ForecastsPage';
import { api } from '../api/client';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getForecastRuns: vi.fn(),
    getModels: vi.fn(),
    getSettings: vi.fn(),
    getForecastSummary: vi.fn(),
    getForecastExplanation: vi.fn(),
    getForecastEvaluation: vi.fn(),
    getAggregateEvaluation: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({
  useAuth: vi.fn(),
}));

import { useAuth } from '../context/AuthContext';

const runBase = {
  id: 'run-1',
  facility_id: 'fac-1',
  medicine_id: 'med-1',
  model_version_id: 'model-1',
  generated_at: '2026-12-28T10:00:00Z',
  forecast_start_date: '2026-12-29',
  horizon_days: 14,
  data_points_used: 90,
  mae: 1.2,
  status: 'COMPLETED',
  error_message: null,
};

function setupMocks(stockoutDaysCorrected: number | null) {
  const run = { ...runBase, stockout_days_corrected: stockoutDaysCorrected };
  vi.mocked(api.getFacilities).mockResolvedValue({ data: [], pagination: {} as never });
  vi.mocked(api.getMedicines).mockResolvedValue({ data: [], pagination: {} as never });
  vi.mocked(api.getForecastRuns).mockResolvedValue({ data: [run], pagination: {} as never });
  vi.mocked(api.getModels).mockResolvedValue([]);
  vi.mocked(api.getSettings).mockRejectedValue(new Error('no settings'));
  vi.mocked(api.getForecastSummary).mockResolvedValue({ run, points: [] } as never);
  vi.mocked(api.getForecastExplanation).mockResolvedValue({
    model: 'MOVING_AVERAGE_7D',
    training_start: '2026-10-01',
    training_end: '2026-12-28',
    training_observations: 90,
    features: [],
    note: 'Synthetic explanation.',
  } as never);
  vi.mocked(api.getForecastEvaluation).mockResolvedValue({
    start_date: '2026-10-01',
    end_date: '2026-12-28',
    evaluated_series: 0,
    methodology: 'Temporal holdout.',
    data_note: 'Synthetic data.',
    results: [],
  } as never);
  vi.mocked(api.getAggregateEvaluation).mockResolvedValue(null);
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(useAuth).mockReturnValue({
    user: {
      id: 'usr-1',
      email: 'manager@test.example',
      full_name: 'Manager',
      is_active: true,
      created_at: '2026-01-01T00:00:00Z',
      role: { id: 'r-2', code: 'SUPPLY_CHAIN_MANAGER', name: 'Supply Chain Manager' },
    },
  } as never);
});

afterEach(() => cleanup());

describe('Stockout days adjusted message', () => {
  it('shows the adjusted count when the forecast run corrected stockout days', async () => {
    setupMocks(3);
    render(<ForecastsPage />);
    expect(
      await screen.findByText('3 stockout days adjusted in training data')
    ).toBeInTheDocument();
  });

  it('hides the message when the count is zero or missing', async () => {
    setupMocks(0);
    render(<ForecastsPage />);
    await screen.findByText(/Forecast Runs \(1\)/);
    expect(
      screen.queryByText(/stockout days adjusted in training data/)
    ).not.toBeInTheDocument();
  });
});
