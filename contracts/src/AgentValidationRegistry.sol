// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

/// @dev The three reads the registry needs from an ERC-8004 Identity Registry (ERC-721).
interface IIdentityRegistry {
    function ownerOf(uint256 tokenId) external view returns (address);
    function getApproved(uint256 tokenId) external view returns (address);
    function isApprovedForAll(address owner, address operator) external view returns (bool);
}

/// @title AgentValidationRegistry
/// @notice ERC-8004 Validation Registry. An agent's owner asks a named validator to
///         check a piece of work, identified by the hash of its input and output; the
///         validator answers 0-100.
/// @dev    A non-upgradeable port of the reference ValidationRegistryUpgradeable
///         (github.com/erc-8004/erc-8004-contracts): same functions, events and checks.
///         The reference is not deployed on any network yet; a constructor replaces its
///         proxy initializer and ownership, which nothing here needs.
contract AgentValidationRegistry {
    event ValidationRequest(
        address indexed validatorAddress, uint256 indexed agentId, string requestURI, bytes32 indexed requestHash
    );

    event ValidationResponse(
        address indexed validatorAddress,
        uint256 indexed agentId,
        bytes32 indexed requestHash,
        uint8 response,
        string responseURI,
        bytes32 responseHash,
        string tag
    );

    struct ValidationStatus {
        address validatorAddress;
        uint256 agentId;
        uint8 response; // 0..100
        bytes32 responseHash;
        string tag;
        uint256 lastUpdate;
        bool hasResponse;
    }

    IIdentityRegistry public immutable identityRegistry;

    mapping(bytes32 => ValidationStatus) private validations;
    mapping(uint256 => bytes32[]) private agentValidations;
    mapping(address => bytes32[]) private validatorRequests;

    constructor(address identityRegistry_) {
        require(identityRegistry_ != address(0), "bad identity");
        identityRegistry = IIdentityRegistry(identityRegistry_);
    }

    function getIdentityRegistry() external view returns (address) {
        return address(identityRegistry);
    }

    function validationRequest(address validatorAddress, uint256 agentId, string calldata requestURI, bytes32 requestHash)
        external
    {
        require(validatorAddress != address(0), "bad validator");
        require(validations[requestHash].validatorAddress == address(0), "exists");

        address owner = identityRegistry.ownerOf(agentId);
        require(
            msg.sender == owner || identityRegistry.isApprovedForAll(owner, msg.sender)
                || identityRegistry.getApproved(agentId) == msg.sender,
            "Not authorized"
        );

        validations[requestHash] = ValidationStatus({
            validatorAddress: validatorAddress,
            agentId: agentId,
            response: 0,
            responseHash: bytes32(0),
            tag: "",
            lastUpdate: block.timestamp,
            hasResponse: false
        });
        agentValidations[agentId].push(requestHash);
        validatorRequests[validatorAddress].push(requestHash);

        emit ValidationRequest(validatorAddress, agentId, requestURI, requestHash);
    }

    function validationResponse(
        bytes32 requestHash,
        uint8 response,
        string calldata responseURI,
        bytes32 responseHash,
        string calldata tag
    ) external {
        ValidationStatus storage s = validations[requestHash];
        require(s.validatorAddress != address(0), "unknown");
        require(msg.sender == s.validatorAddress, "not validator");
        require(response <= 100, "resp>100");
        s.response = response;
        s.responseHash = responseHash;
        s.tag = tag;
        s.lastUpdate = block.timestamp;
        s.hasResponse = true;
        emit ValidationResponse(s.validatorAddress, s.agentId, requestHash, response, responseURI, responseHash, tag);
    }

    function getValidationStatus(bytes32 requestHash)
        external
        view
        returns (
            address validatorAddress,
            uint256 agentId,
            uint8 response,
            bytes32 responseHash,
            string memory tag,
            uint256 lastUpdate
        )
    {
        ValidationStatus memory s = validations[requestHash];
        require(s.validatorAddress != address(0), "unknown");
        return (s.validatorAddress, s.agentId, s.response, s.responseHash, s.tag, s.lastUpdate);
    }

    function getSummary(uint256 agentId, address[] calldata validatorAddresses, string calldata tag)
        external
        view
        returns (uint64 count, uint8 avgResponse)
    {
        uint256 total;
        bytes32[] storage hashes = agentValidations[agentId];
        for (uint256 i; i < hashes.length; i++) {
            ValidationStatus storage s = validations[hashes[i]];
            if (s.hasResponse && _validatorMatches(s.validatorAddress, validatorAddresses) && _tagMatches(s.tag, tag)) {
                total += s.response;
                count++;
            }
        }
        avgResponse = count > 0 ? uint8(total / count) : 0;
    }

    function getAgentValidations(uint256 agentId) external view returns (bytes32[] memory) {
        return agentValidations[agentId];
    }

    function getValidatorRequests(address validatorAddress) external view returns (bytes32[] memory) {
        return validatorRequests[validatorAddress];
    }

    function _validatorMatches(address validator, address[] calldata filter) private pure returns (bool) {
        if (filter.length == 0) return true;
        for (uint256 j; j < filter.length; j++) {
            if (validator == filter[j]) return true;
        }
        return false;
    }

    function _tagMatches(string storage tag, string calldata filter) private pure returns (bool) {
        return bytes(filter).length == 0 || keccak256(bytes(tag)) == keccak256(bytes(filter));
    }
}
