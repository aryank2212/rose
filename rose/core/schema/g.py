"""Settings for team g: run the numbers, voice charts, power bill, battery forecast."""

SCHEMA = {
    "charts": {
        "record": (bool, True, "Record CPU, RAM, GPU temperature, battery and power draw in the background for charts."),
        "sample_minutes": (int, 5, "Minutes between metric samples."),
        "keep_days": (int, 30, "Days of metric samples to keep."),
    },
    "power": {
        "laptop_watts": ((int, float), 35.0, "Laptop power draw at full load in watts, used when it can't be measured."),
        "anton_watts": ((int, float), 60.0, "anton's power draw at full load in watts, used when RAPL can't be read."),
        "track_anton": (bool, True, "Sample anton's power over ssh along with the other metrics."),
        "rate_per_kwh": ((int, float), 8.0, "Electricity price per kWh."),
        "currency": (str, "₹", "Currency symbol for the power bill."),
    },
    "numbers": {
        "timeout_seconds": (int, 15, "Longest a calculation may run."),
        "open_charts": (bool, True, "Open the chart a calculation makes."),
    },
}
