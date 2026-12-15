classdef TestAdsb < matlab.unittest.TestCase
    % Keep the standalone functions callable from MATLAB and discoverable
    % by runtests. Each method runs one study with its own fixtures.
    methods (Test)
        function sigmfReader(~)
            testDecodeSigmf();
        end
        function preamble(~)
            testPreambleStudyReceiver();
        end
        function waveform(~)
            testGenerateAdsbSigmf();
        end
        function fleet(~)
            testGenerateAdsbFleetSigmf();
        end
        function pair(~)
            testGenerateAdsbPairSigmf();
        end
        function earthPaths(~)
            testAdsbEarthPaths();
        end
        function collision(~)
            testCollisionStudyReceiver();
        end
    end
end
