import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { StockoutRiskPage } from '../pages/StockoutRiskPage';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';
import type { RefreshJob, User } from '../types/api';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getRiskAssessments: vi.fn(),
    getRiskExplanation: vi.fn(),
    getSettings: vi.fn(),
    getLatestRefreshJob: vi.fn(),
    startRefreshJob: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({ useAuth: vi.fn() }));

const baseUser = {
  id: 'usr-base',
  email: 'user@test.example',
  full_name: 'Test User',
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const admin: User = {
  ...baseUser,
  id: 'usr-admin',
  role: { id: 'r-1', code: 'ADMINISTRATOR', name: 'Administrator' },
};

const officer: User = {
  ...baseUser,
  id: 'usr-officer',
  role: { id: 'r-3', code: 'INVENTORY_OFFICER', name: 'Inventory Officer' },
};

const facilities = {
  data: [{ id: 'fac-1', code: 'F1', name: 'Test Facility', is_active: true, created_at: '' }],
  pagination: { page: 1, page_size: 50, total: 1, total_pages: 1 },
};
const medicines = {
  data: [{
    id: 'med-1',
    code: 'M1',
    generic_name: 'Amoxicillin',
    unit_of_measure: 'capsules',
    is_active: true,
    created_at: '',
  }],
  pagination: { page: 1, page_size: 200, total: 1, total_pages: 1 },
};

function job(overrides: Partial<RefreshJob> = {}): RefreshJob {
  return {
    id: 'job-1',
    status: 'running',
    model: 'MOVING_AVERAGE_7D',
    horizon: 30,
    total: 248,
    succeeded: 0,
    failed: 0,
    failure_reasons: [],
    started_by: 'usr-admin',
    started_at: '2026-12-31T10:00:00Z',
    updated_at: '2026-12-31T10:00:00Z',
    finished_at: null,
    ...overrides,
  };
}

beforeEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.mocked(useAuth).mockReturnValue({ user: admin } as never);
  vi.mocked(api.getFacilities).mockResolvedValue(facilities as never);
  vi.mocked(api.getMedicines).mockResolvedValue(medicines as never);
  vi.mocked(api.getRiskAssessments).mockResolvedValue({
    data: [],
    pagination: { page: 1, page_size: 50, total: 0, total_pages: 1 },
  } as never);
  vi.mocked(api.getSettings).mockResolvedValue({
    application_name: 'MedStock Insight API',
    application_version: '0.1.0',
    environment: 'test',
    forecast_default_horizon_days: 14,
    reporting_default_days: 30,
    timezone: 'Africa/Nairobi',
    stockout_thresholds: {
      critical_days: 5,
      high_days: 10,
      medium_days: 15,
      out_of_stock_is_critical: true,
    },
    updated_at: null,
    updated_by: null,
    updated_by_name: null,
  });
  vi.mocked(api.getLatestRefreshJob).mockResolvedValue(null);
  vi.mocked(api.startRefreshJob).mockResolvedValue(job());
});

afterEach(() => cleanup());

describe('Refresh all risk assessments', () => {
  it('opens a confirmation with model and settings horizon, then starts the job', async () => {
    render(<StockoutRiskPage />);
    const trigger = await screen.findByRole('button', { name: 'Refresh all' });
    fireEvent.click(trigger);

    const modelSelect = screen.getByLabelText('Model') as HTMLSelectElement;
    expect(modelSelect.value).toBe('MOVING_AVERAGE_7D');
    const horizonSelect = screen.getByLabelText('Horizon') as HTMLSelectElement;
    await waitFor(() => expect(horizonSelect.value).toBe('14'));

    fireEvent.change(modelSelect, { target: { value: 'RANDOM_FOREST' } });
    fireEvent.change(horizonSelect, { target: { value: '7' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm refresh' }));

    await waitFor(() =>
      expect(api.startRefreshJob).toHaveBeenCalledWith({
        model_code: 'RANDOM_FOREST',
        horizon_days: 7,
      }),
    );
  });

  it('resumes a running job after reload and shows progress and failures', async () => {
    vi.mocked(api.getLatestRefreshJob).mockResolvedValue(
      job({
        succeeded: 117,
        failed: 3,
        failure_reasons: [
          {
            facility_id: 'fac-1',
            medicine_id: 'med-1',
            reason: 'Stock records are out of date',
          },
        ],
      }),
    );

    render(<StockoutRiskPage />);

    expect(await screen.findByText('120 of 248, 3 failed')).toBeInTheDocument();
    expect(screen.getByText('Stock records are out of date')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Refresh all' })).toBeDisabled();
  });

  it('polls progress, reloads the table on completion and shows failure details', async () => {
    const running = job({ succeeded: 10, failed: 1, total: 20 });
    const completed = job({
      status: 'completed',
      succeeded: 19,
      failed: 1,
      total: 20,
      failure_reasons: [
        {
          facility_id: 'fac-1',
          medicine_id: 'med-1',
          reason: 'Insufficient consumption history',
        },
      ],
      finished_at: '2026-12-31T10:01:00Z',
    });
    vi.mocked(api.startRefreshJob).mockResolvedValue(running);
    vi.mocked(api.getLatestRefreshJob)
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(completed);

    render(<StockoutRiskPage />);
    await screen.findByRole('button', { name: 'Refresh all' });
    await waitFor(() => expect(api.getRiskAssessments).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: 'Refresh all' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm refresh' }));

    expect(await screen.findByText('11 of 20, 1 failed')).toBeInTheDocument();
    expect(await screen.findByText('Refresh complete', {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByText('Insufficient consumption history')).toBeInTheDocument();
    await waitFor(() => expect(api.getRiskAssessments).toHaveBeenCalledTimes(2));
  });

  it('hides the refresh control from inventory officers', async () => {
    vi.mocked(useAuth).mockReturnValue({ user: officer } as never);
    render(<StockoutRiskPage />);
    await screen.findByText('No Risk Records Found');
    expect(screen.queryByRole('button', { name: 'Refresh all' })).not.toBeInTheDocument();
    expect(api.getLatestRefreshJob).not.toHaveBeenCalled();
  });
});
