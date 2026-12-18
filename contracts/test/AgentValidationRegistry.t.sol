// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {AgentValidationRegistry} from "../src/AgentValidationRegistry.sol";

interface CheatVm {
    function prank(address) external;
    function expectRevert(bytes calldata) external;
}

/// An ERC-8004 identity registry reduced to who owns which agent.
contract MockIdentity {
    mapping(uint256 => address) public ownerOf;
    mapping(uint256 => address) public getApproved;
    mapping(address => mapping(address => bool)) public isApprovedForAll;

    function setOwner(uint256 id, address owner) external {
        ownerOf[id] = owner;
    }

    function approve(uint256 id, address who) external {
        getApproved[id] = who;
    }
}

contract AgentValidationRegistryTest {
    CheatVm internal constant vm = CheatVm(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);

    address internal constant OWNER = address(0xA11CE);
    address internal constant VALIDATOR = address(0xBEEF);
    address internal constant STRANGER = address(0xBAD);
    uint256 internal constant AGENT = 7;
    bytes32 internal constant HASH = keccak256("candles+findings");

    MockIdentity internal identity;
    AgentValidationRegistry internal registry;

    function setUp() public {
        identity = new MockIdentity();
        identity.setOwner(AGENT, OWNER);
        registry = new AgentValidationRegistry(address(identity));
    }

    function _request(bytes32 h) internal {
        vm.prank(OWNER);
        registry.validationRequest(VALIDATOR, AGENT, "https://api.example/req", h);
    }

    function test_owner_can_request_and_it_is_listed() public {
        _request(HASH);
        bytes32[] memory forAgent = registry.getAgentValidations(AGENT);
        bytes32[] memory forValidator = registry.getValidatorRequests(VALIDATOR);
        require(forAgent.length == 1 && forAgent[0] == HASH, "agent list");
        require(forValidator.length == 1 && forValidator[0] == HASH, "validator list");
    }

    function test_approved_operator_can_request() public {
        identity.approve(AGENT, STRANGER);
        vm.prank(STRANGER);
        registry.validationRequest(VALIDATOR, AGENT, "", HASH);
    }

    function test_stranger_cannot_request() public {
        vm.prank(STRANGER);
        vm.expectRevert(bytes("Not authorized"));
        registry.validationRequest(VALIDATOR, AGENT, "", HASH);
    }

    function test_the_same_hash_cannot_be_requested_twice() public {
        _request(HASH);
        vm.prank(OWNER);
        vm.expectRevert(bytes("exists"));
        registry.validationRequest(VALIDATOR, AGENT, "", HASH);
    }

    function test_only_the_named_validator_responds() public {
        _request(HASH);
        vm.prank(STRANGER);
        vm.expectRevert(bytes("not validator"));
        registry.validationResponse(HASH, 100, "", bytes32(0), "re-execution");
    }

    function test_a_response_above_100_is_refused() public {
        _request(HASH);
        vm.prank(VALIDATOR);
        vm.expectRevert(bytes("resp>100"));
        registry.validationResponse(HASH, 101, "", bytes32(0), "re-execution");
    }

    function test_status_reports_the_response() public {
        _request(HASH);
        vm.prank(VALIDATOR);
        registry.validationResponse(HASH, 100, "", keccak256("out"), "re-execution");
        (address v, uint256 id, uint8 r, bytes32 rh, string memory tag,) = registry.getValidationStatus(HASH);
        require(v == VALIDATOR && id == AGENT && r == 100 && rh == keccak256("out"), "status");
        require(keccak256(bytes(tag)) == keccak256("re-execution"), "tag");
    }

    function test_summary_averages_only_answered_requests() public {
        _request(HASH);
        _request(keccak256("second"));
        _request(keccak256("unanswered"));
        vm.prank(VALIDATOR);
        registry.validationResponse(HASH, 100, "", bytes32(0), "re-execution");
        vm.prank(VALIDATOR);
        registry.validationResponse(keccak256("second"), 0, "", bytes32(0), "re-execution");
        (uint64 count, uint8 avg) = registry.getSummary(AGENT, new address[](0), "");
        require(count == 2 && avg == 50, "summary");
        (uint64 tagged,) = registry.getSummary(AGENT, new address[](0), "other");
        require(tagged == 0, "tag filter");
    }
}
