# Web interface and reports

The web interface is a local workspace for running analysis and reviewing
existing results.

## Start the interface

Install `.[web]`, build `webapp/frontend`, then run `trajectory-web`.

The default address is `http://127.0.0.1:8765`.

## Analyze new traces

1. Select a trajectory folder.
2. Configure the model connection.
3. Select analysis settings.
4. Run the analysis.
5. Inspect findings and export a report.

Running analysis sends trajectory content to the configured model service.

## Review existing results

Import `analysis_results.json` to inspect saved findings.

This workflow does not require an API key or rerun analyzers.
Original trajectories are optional. Without them, the interface shows saved
findings and evidence descriptions but cannot reconstruct the complete trace.

Imported result text remains untrusted data and must not be executed.

## Export HTML

Use the report export action or:

    trajectory-report analysis_results.json --output report.html

The exported HTML is self-contained and can be opened without the local server.
Report generation is offline and uses the same statistics and rendering logic
as the web view.

## Save as PDF

Open the report in a browser and choose Print → Save as PDF.

The first release does not require Playwright, Chromium downloads, or a separate
PDF renderer. Browser-generated pagination may vary across platforms.

## Data and security

The interface is intended for local single-user use.
Do not expose it publicly without a separate authentication and deployment review.

Saved results and reports may contain sensitive trace excerpts. Review them
before sharing.