import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import '@testing-library/jest-dom/vitest';
import { ConsumptionLogPage } from '../pages/ConsumptionLogPage';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';
import { inputDate } from '../utils/date';
import type { ConsumptionResponse, SystemSettings } from '../types/api';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getSettings: vi.fn(),
    getConsumptionLog: vi.fn(),
    createTransaction: vi.fn(),
    getInventoryBalances: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({ useAuth: vi.fn() }));

vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  LineChart: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  CartesianGrid: () => null,
  XAxis: () => null,
  YAxis: () => null,
  Tooltip: () => null,
  Line: () => null,
}));

const admin = {
  id: 'usr-admin',
  email: 'admin@test.example',
  full_name: 'Test Administrator',
  role: { id: 'r-1', code: 'ADMINISTRATOR' as const, name: 'Administrator' },
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const settings: SystemSettings = {
  application_name: 'MedStock Insight API',
  application_version: '0.1.0',
  environment: 'test',
  forecast_default_horizon_days: 30,
  reporting_default_days: 30,
  timezone: 'Africa/Nairobi',
  stockout_thresholds: {
    critical_days: 5,
    high_days: 10,
    medium_days: 15,
    out_of_stock_is_critical: true,
  },
  updated_at: '2026-11-02T12:00:00Z',
  updated_by_name: 'Test Administrator',
};

const consumption: ConsumptionResponse = {
  data: [{
    id: 'tx-1',
    facility_id: 'fac-1',
    facility_name: 'Test Facility',
    medicine_id: 'med-1',
    medicine_name: 'Amoxicillin 500 mg Capsule',
    unit_of_measure: 'capsules',
    quantity: 12,
    transaction_date: '2026-11-01',
    reference_number: 'REF-1',
    notes: 'Dispensed to ward',
    recorded_by: 'usr-officer',
    recorded_by_name: 'Test Officer',
    created_at: '2026-11-01T10:00:00Z',
  }],
  pagination: { page: 1, page_size: 25, total: 1, total_pages: 1 },
  summary: {
    total_quantity: 12,
    transaction_count: 1,
    distinct_medicines: 1,
    days_covered: 1,
    daily_average: 12,
    first_date: '2026-11-01',
    last_date: '2026-11-01',
  },
  trend: [{ date: '2026-11-01', quantity: 12, transaction_count: 1 }],
};

beforeEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.mocked(useAuth).mockReturnValue({ user: admin } as never);
  vi.mocked(api.getFacilities).mockResolvedValue({
    data: [{ id: 'fac-1', code: 'F1', name: 'Test Facility', is_active: true, created_at: '' }],
    pagination: { page: 1, page_size: 50, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getMedicines).mockResolvedValue({
    data: [{
      id: 'med-1',
      code: 'M1',
      generic_name: 'Amoxicillin',
      strength: '500 mg',
      dosage_form: 'Capsule',
      unit_of_measure: 'capsules',
      is_active: true,
      created_at: '',
    }],
    pagination: { page: 1, page_size: 200, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getSettings).mockResolvedValue(settings);
  vi.mocked(api.getConsumptionLog).mockResolvedValue(consumption);
});

afterEach(() => cleanup());

describe('Consumption record date limit', () => {
  it('caps the record dialog date input at today', async () => {
    render(<ConsumptionLogPage />);
    await screen.findByText('REF-1');
    fireEvent.click(screen.getByRole('button', { name: /Record Consumption/i }));
    const form = screen.getByRole('form', { name: 'Record consumption form' });

    expect(within(form).getByLabelText('Date')).toHaveAttribute('max', inputDate(new Date()));
  });
});
