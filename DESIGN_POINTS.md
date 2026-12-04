# 42LoadRouter Design Points
_Relay-Operated, Unipolar Test-load Exclusive Router_

## High-level requirements
The requirements are ranked from most important to least impotant.

|Requirements|Reasoning|
| :--- | :--- |
|0. For EFuse testing, assume 48V10A max output| [eFUSE_Test_TestSpec.xlsx](https://42dot.sharepoint.com/:x:/r/sites/42dotVietnam/Shared%20Documents/Vietnam_QA/01.%20SDV%20QA/04_Testcase_Result/GCS%20E-fuse_Test%20Case.xlsx?d=w6c93c8871c8e58692120abc8d27b7714&csf=1&web=1&e=1iWqB8)|
|1. Master switch handling safe-state|Default safe-state for reset, disconnect, brownout event|
|2. __Break-before-make__ mechanism at both __hardware and software level__| Ensure no shorting between pins |
|3. __Verifiable relay contatct state__ i.e. actually close or not| Ensure no false negative/positive result|
|4. Up to __8 pins__ per single E-load|[eFUSE_Test_TestSpec.xlsx](https://42dot.sharepoint.com/:x:/r/sites/42dotVietnam/Shared%20Documents/Vietnam_QA/01.%20SDV%20QA/04_Testcase_Result/GCS%20E-fuse_Test%20Case.xlsx?d=w6c93c8871c8e58692120abc8d27b7714&csf=1&web=1&e=1iWqB8)|
|5. Remote control over USB| Same physical protocols as other instruments|
|6. Manual override| Allow for emergency shutdown, fault isolation & debugging purposes |
|7. Physical observable indicators for device status| For debugging purposes|

## Implementation
### Break-before-make mechanism
| Hardware Requirement | Reasoning | Implementation
| :--- | :--- | ---: |
|Use demultiplexer subcircuit to select the desired relay| Ensuring at one time, only one relay is used for testing | Demultiplexer IC |
|Use edge detection subcircuit to produce a positive/negative pulse to disable all demux outputs| Ensuring that during channel switching in live-power test, __all pins are open momentarily__ before the desired pin is close. __Thus, no pins shorting__| RC differentiator pulse generator |
|Debounce must be implemented for relay selection subcircuit| Eliminate glitching problems of momentary blanking subcircuit | RC debounce circuit |

| Software Implementation | Reasoning | Implementation
| :--- | :--- | :--- |


